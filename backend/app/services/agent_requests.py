"""Requests between agent roles: the record behind ``request_help`` (Plan 12 C2).

This module stores a request and lists them. Nothing here acts on one: the orchestrator that
routes a request to its role and brings the answer back is ``services/agent_orchestration.py``.

Who may ask is decided twice. The asker's **profile** names the roles it may ask
(``AgentRole.request_targets``) and its **row** carries ``allow_requests``, stamped when the run
was created. A target must also be **routed**: a role with an orchestrator route. A request to a
role nobody handles would hold the workspace's one open slot for good, so the tool is offered only
for routed targets.

A request's ``need`` is text an LLM wrote after reading the repository: it is stored and shown
as text, and never reaches an audit entry.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import AgentRequest, AgentRun
from app.models.agent_request import NEED_MAX_CHARS, OPEN_AGENT_REQUEST_STATUSES
from app.services.agent_roles import REQUEST_HELP, AgentRole, agent_role
from app.services.audit import AuditLogService
from app.services.capacity import ACTIVE_RUN_STATUSES
from app.services.notifications import NotificationRuntime, notification_runtime

logger = structlog.get_logger(__name__)

# Roles the orchestrator can route a request to: the keys of its route table
# (services/agent_orchestration.py ``ROUTES``; a test keeps the two equal).
ROUTED_ROLES: frozenset[str] = frozenset({"devops", "qa", "architect"})

ONE_OPEN_REQUEST_INDEX = "uq_agent_requests_one_open_per_workspace"
OPEN_REQUEST_MESSAGE = "A request is already open in this workspace; end your turn."


class AgentRequestError(Exception):
    """The request was not recorded. The message is written for the asking agent to read."""


def request_targets(role: AgentRole) -> tuple[str, ...]:
    """The roles a run of ``role`` can ask right now: named by its profile and routed."""
    return tuple(target for target in role.request_targets if target in ROUTED_ROLES)


def may_ask(run: AgentRun) -> bool:
    """Whether ``run`` is offered ``request_help``: its profile has the tool and a routed
    target, its row allows requests, and it has a conversation an answer can come back to."""
    role = agent_role(run.role or "developer")
    return (
        REQUEST_HELP in role.tools
        and bool(run.allow_requests)
        and run.session_id is not None
        and bool(request_targets(role))
    )


def request_hint(request: AgentRequest) -> dict:
    """What is published after a request changes. A hint, not the data: clients refetch the
    list. ``hint`` marks the frame as not being a notification."""
    return {
        "hint": "agent_request",
        "workspace_id": str(request.workspace_id),
        "session_id": str(request.session_id) if request.session_id else None,
        "request_id": str(request.id),
        "status": request.status,
    }


async def create_request(
    session: AsyncSession,
    settings: Settings,
    *,
    run_id: UUID,
    to_role: str,
    need: str,
    runtime: NotificationRuntime = notification_runtime,
) -> AgentRequest:
    """Record the request an active run leaves for ``to_role``. Commits, then publishes a hint."""
    run = await session.get(AgentRun, run_id)
    if run is None or run.status not in ACTIVE_RUN_STATUSES or not may_ask(run):
        raise AgentRequestError("This run cannot ask another role for help.")
    targets = request_targets(agent_role(run.role or "developer"))
    if to_role not in targets:
        raise AgentRequestError(
            f"There is no '{to_role}' role to ask. You can ask: {', '.join(targets)}."
        )
    need = need.strip()
    if not need:
        raise AgentRequestError("Say what you need.")
    if len(need) > NEED_MAX_CHARS:
        raise AgentRequestError(f"Describe the need in at most {NEED_MAX_CHARS} characters.")

    asked = await session.scalar(
        select(func.count())
        .select_from(AgentRequest)
        .where(AgentRequest.session_id == run.session_id)
    )
    if (asked or 0) >= settings.agent_requests_per_session:
        raise AgentRequestError(
            f"This conversation has used its {settings.agent_requests_per_session} requests. "
            "Finish with what is there and say what is still missing."
        )
    open_id = await session.scalar(
        select(AgentRequest.id)
        .where(
            AgentRequest.workspace_id == run.workspace_id,
            AgentRequest.status.in_(OPEN_AGENT_REQUEST_STATUSES),
        )
        .limit(1)
    )
    if open_id is not None:
        raise AgentRequestError(OPEN_REQUEST_MESSAGE)

    request = AgentRequest(
        workspace_id=run.workspace_id,
        session_id=run.session_id,
        from_run_id=run.id,
        from_role=run.role,
        to_role=to_role,
        need=need,
        status="pending",
    )
    try:
        # Savepoint: losing the race for the one open request rolls back only this insert.
        async with session.begin_nested():
            session.add(request)
            await session.flush()
    except IntegrityError as error:
        if ONE_OPEN_REQUEST_INDEX in str(error.orig):
            raise AgentRequestError(OPEN_REQUEST_MESSAGE) from None
        raise
    await session.commit()
    # The request exists from here on. Nothing below may turn that into a failure: the asker
    # would be told to carry on while its request holds the workspace's one open slot.
    try:
        await session.refresh(request)
        # The run's creator is the actor, as for a command proposal. Never the need's text.
        await AuditLogService(session).record(
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            action="agent_request_created",
            target_type="agent_request",
            target_id=request.id,
            metadata={
                "from_run_id": str(run.id),
                "from_role": request.from_role,
                "to_role": request.to_role,
            },
        )
    except Exception:
        logger.exception("agent_request_audit_failed", request_id=str(request.id))
    await publish_request_hint(request, run.user_id, runtime)
    return request


async def publish_request_hint(
    request: AgentRequest, user_id: UUID, runtime: NotificationRuntime = notification_runtime
) -> None:
    """Tell the user's open pages a request changed. Call it only after the change is
    committed; a lost hint costs nothing, because the list endpoint is the source of truth."""
    try:
        await runtime.publish(user_id, request_hint(request))
    except Exception:
        logger.exception("agent_request_hint_failed", request_id=str(request.id))


async def list_requests(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    session_id: UUID | None = None,
    limit: int = 50,
) -> list[AgentRequest]:
    query = select(AgentRequest).where(AgentRequest.workspace_id == workspace_id)
    if session_id is not None:
        query = query.where(AgentRequest.session_id == session_id)
    result = await session.execute(
        query.order_by(AgentRequest.created_at.desc(), AgentRequest.id).limit(limit)
    )
    return list(result.scalars().all())


def handler_run_ids():
    """Subquery: every agent run that was started to handle a request."""
    return select(AgentRequest.handler_run_id).where(AgentRequest.handler_run_id.is_not(None))


async def is_handler_run(session: AsyncSession, run_id: UUID) -> bool:
    """Whether ``run_id`` was started by the orchestrator to handle a request."""
    found = await session.scalar(
        select(AgentRequest.id).where(AgentRequest.handler_run_id == run_id).limit(1)
    )
    return found is not None


async def open_request_handled_by(session: AsyncSession, run_id: UUID) -> UUID | None:
    """The open request ``run_id`` is the handler of, if any."""
    return await session.scalar(
        select(AgentRequest.id)
        .where(
            AgentRequest.handler_run_id == run_id,
            AgentRequest.status.in_(OPEN_AGENT_REQUEST_STATUSES),
        )
        .limit(1)
    )


async def pending_request_from(session: AsyncSession, run_id: UUID) -> UUID | None:
    """The request ``run_id`` left that nobody has picked up yet, if any."""
    return await session.scalar(
        select(AgentRequest.id)
        .where(AgentRequest.from_run_id == run_id, AgentRequest.status == "pending")
        .limit(1)
    )


async def end_session_requests(session: AsyncSession, session_id: UUID) -> list[UUID]:
    """Before a conversation is deleted: its open request has nowhere to be answered, so it
    ends ``failed`` with no answer run. Does not commit. Returns the handler runs that were
    working on those requests, for the caller to stop after its commit."""
    now = datetime.now(UTC)
    handler_ids = await session.scalars(
        update(AgentRequest)
        .where(
            AgentRequest.session_id == session_id,
            AgentRequest.status.in_(OPEN_AGENT_REQUEST_STATUSES),
        )
        .values(
            status="failed",
            result="The conversation that asked was deleted.",
            resolved_at=now,
            answered_at=now,
        )
        .returning(AgentRequest.handler_run_id)
        .execution_options(synchronize_session=False)
    )
    return [handler_id for handler_id in handler_ids if handler_id is not None]


async def close_session_requests(
    session: AsyncSession, session_id: UUID, result: str
) -> list[UUID]:
    """Plan 12 C8: nobody is to be answered in this conversation any more (its Spec Kit phase
    was stopped or interrupted). An open request ends ``failed`` with ``result``; one that has
    ended but was not answered keeps its outcome. Both get ``answered_at`` and no answer run, so
    no driver continues the conversation. Does not commit. Returns the handler runs of the
    requests that were open, for the caller to stop after its commit."""
    now = datetime.now(UTC)
    handler_ids = await session.scalars(
        update(AgentRequest)
        .where(
            AgentRequest.session_id == session_id,
            AgentRequest.status.in_(OPEN_AGENT_REQUEST_STATUSES),
        )
        .values(status="failed", result=result, resolved_at=now, answered_at=now)
        .returning(AgentRequest.handler_run_id)
        .execution_options(synchronize_session=False)
    )
    handlers = [handler_id for handler_id in handler_ids if handler_id is not None]
    await session.execute(
        update(AgentRequest)
        .where(AgentRequest.session_id == session_id, AgentRequest.answered_at.is_(None))
        .values(answered_at=now)
        .execution_options(synchronize_session=False)
    )
    return handlers
