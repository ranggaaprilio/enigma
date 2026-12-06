"""Plan 12 C6: what the floor view draws for one conversation, read from existing rows.

One query per kind and no state of its own. A handler run and a reviewer run carry no
``session_id``: the first is found through its request, the second through the verification
(its column while the round runs, the ``review`` evidence afterwards).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentRequest,
    AgentRun,
    AgentSession,
    SpecPhase,
    VerificationEvidence,
    VerificationRun,
)

RUN_LIMIT = 100
REQUEST_LIMIT = 50


class FloorSessionNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class FloorEvidence:
    kind: str
    status: str
    agent_run_id: UUID | None


@dataclass(frozen=True)
class FloorVerification:
    id: UUID
    status: str
    source_agent_run_id: UUID | None
    reviewer_run_id: UUID | None
    evidence: list[FloorEvidence]
    # Not returned: the fix run in flight, which finds the run when it has no session (a fix of
    # a Spec Kit verification has no source run to take one from).
    fix_run_id: UUID | None = None


@dataclass(frozen=True)
class Floor:
    session_id: UUID
    runs: list[AgentRun]
    requests: list[AgentRequest]
    verification: FloorVerification | None
    probes_count: int


def _run_id(value: object) -> UUID | None:
    """``detail.agent_run_id`` is JSON a step wrote; anything that is not a UUID is dropped."""
    try:
        return UUID(str(value))
    except ValueError:
        return None


async def _latest_verification(
    session: AsyncSession, conversation: AgentSession
) -> FloorVerification | None:
    # A Spec Kit verification has no source run: it is linked to the workflow, whose implement
    # phase names this conversation (the current attempt's only, so runs of an earlier attempt
    # are left out by time too).
    implement_of = select(SpecPhase.workflow_id).where(
        SpecPhase.session_id == conversation.id, SpecPhase.phase == "implement"
    )
    run = await session.scalar(
        select(VerificationRun)
        .outerjoin(AgentRun, AgentRun.id == VerificationRun.source_agent_run_id)
        .where(
            VerificationRun.workspace_id == conversation.workspace_id,
            or_(
                AgentRun.session_id == conversation.id,
                (VerificationRun.spec_workflow_id.in_(implement_of))
                & (VerificationRun.created_at >= conversation.created_at),
            ),
        )
        .order_by(VerificationRun.created_at.desc(), VerificationRun.id.desc())
        .limit(1)
    )
    if run is None:
        return None
    rows = await session.execute(
        select(
            VerificationEvidence.kind,
            VerificationEvidence.status,
            VerificationEvidence.detail["agent_run_id"].astext,
        )
        .where(VerificationEvidence.run_id == run.id)
        .order_by(VerificationEvidence.created_at, VerificationEvidence.id)
    )
    evidence = [
        FloorEvidence(kind, status, _run_id(agent_run_id) if agent_run_id else None)
        for kind, status, agent_run_id in rows
    ]
    return FloorVerification(
        id=run.id,
        status=run.status,
        source_agent_run_id=run.source_agent_run_id,
        reviewer_run_id=run.reviewer_run_id,
        evidence=evidence,
        fix_run_id=run.agent_run_id,
    )


async def read_floor(
    session: AsyncSession,
    workspace_id: UUID,
    session_id: UUID,
    *,
    include_verification: bool,
) -> Floor:
    """The caller has already been checked against the workspace. ``include_verification`` is
    the caller's drive right: every other verification read requires it."""
    conversation = await session.scalar(
        select(AgentSession).where(
            AgentSession.id == session_id, AgentSession.workspace_id == workspace_id
        )
    )
    if conversation is None:
        raise FloorSessionNotFoundError
    requests = list(
        await session.scalars(
            select(AgentRequest)
            .where(
                AgentRequest.workspace_id == workspace_id,
                AgentRequest.session_id == session_id,
            )
            .order_by(AgentRequest.created_at.desc(), AgentRequest.id)
            .limit(REQUEST_LIMIT)
        )
    )
    verification = (
        await _latest_verification(session, conversation) if include_verification else None
    )
    linked = {request.handler_run_id for request in requests}
    if verification is not None:
        linked.add(verification.reviewer_run_id)
        linked.add(verification.fix_run_id)
        linked.update(
            evidence.agent_run_id
            for evidence in verification.evidence
            if evidence.kind in ("review", "fix")
        )
    linked.discard(None)
    newest = await session.scalars(
        select(AgentRun)
        .where(
            AgentRun.workspace_id == workspace_id,
            or_(AgentRun.session_id == session_id, AgentRun.id.in_(linked)),
        )
        .order_by(AgentRun.started_at.desc(), AgentRun.id.desc())
        .limit(RUN_LIMIT)
    )
    probes = (conversation.proposed_criteria or {}).get("probes")
    return Floor(
        session_id=conversation.id,
        runs=list(reversed(list(newest))),
        requests=requests,
        verification=verification,
        probes_count=len(probes) if isinstance(probes, list) else 0,
    )
