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
    session: AsyncSession, workspace_id: UUID, session_id: UUID
) -> FloorVerification | None:
    run = await session.scalar(
        select(VerificationRun)
        .join(AgentRun, AgentRun.id == VerificationRun.source_agent_run_id)
        .where(
            VerificationRun.workspace_id == workspace_id,
            AgentRun.session_id == session_id,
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
        await _latest_verification(session, workspace_id, session_id)
        if include_verification
        else None
    )
    linked = {request.handler_run_id for request in requests}
    if verification is not None:
        linked.add(verification.reviewer_run_id)
        linked.update(
            evidence.agent_run_id for evidence in verification.evidence if evidence.kind == "review"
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
