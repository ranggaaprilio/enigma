"""Checks another role wrote for a conversation's work (Plan 12 C4a) or for a Spec Kit workflow
(C4b).

A QA run that handles a request proposes API probes (Plan 11 B6). They are stored on the
**asker's conversation** (``agent_sessions.proposed_criteria``) with the request and the run that
wrote them, and merged into the criteria when a run of that conversation is verified.

Who can write is decided here, from the rows, not by the caller: the run's profile has the
``propose_probes`` tool, the run is still active, and it is the handler of an open request to its
own role. A developer or fix run therefore has no path to this column: the checks its work is
judged by are not its own to change. A later QA request in the same conversation replaces the
list.

C4b: a QA run started for a Spec Kit workflow's gate writes ``spec_workflows.qa_probes`` through
a second writer, ``record_workflow_probes``, with its own rule read from the rows: the run is the
one the workflow names (``qa_agent_run_id``) and the gate is still ``running``. The two writers
share no flag; ``record_for_run`` picks one from what the run is attached to.

The probes were written by a model that read the repository. They pass ``validate_probe`` when
they are stored and again when they are read (a stored row is not proof they were checked), and
``run_probes`` validates each one once more before it is sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AgentRequest, AgentRun, AgentSession, SpecWorkflow
from app.models.agent_request import OPEN_AGENT_REQUEST_STATUSES
from app.services.agent_roles import agent_role
from app.services.audit import AuditLogService
from app.services.capacity import ACTIVE_RUN_STATUSES
from app.services.verification.probes import (
    MAX_PROBES,
    InvalidProbeError,
    Probe,
    probes_from_rows,
    probes_to_rows,
    validate_probe,
)

logger = structlog.get_logger(__name__)

SOURCE_KEYS = ("role", "request_id", "agent_run_id")


class ProposedProbesError(Exception):
    """The probes were not stored. The message is written for the proposing agent to read."""


@dataclass(frozen=True)
class ProposedProbes:
    probes: tuple[Probe, ...]
    # Who wrote them: ``role``, ``request_id``, ``agent_run_id``. Shown with the evidence.
    source: dict[str, str]


def _checked(probes: tuple[Probe, ...]) -> tuple[Probe, ...]:
    probes = tuple(probes)
    if not probes:
        raise ProposedProbesError("Propose at least one probe.")
    if len(probes) > MAX_PROBES:
        raise ProposedProbesError(
            f"Propose at most {MAX_PROBES} probes; keep the ones that matter."
        )
    for index, probe in enumerate(probes, start=1):
        try:
            validate_probe(probe)
        except InvalidProbeError as error:
            raise ProposedProbesError(f"Probe {index}: {error}. Nothing was stored.") from None
    return probes


def _usable(rows: list | None, **log) -> tuple[Probe, ...]:
    """Stored rows that still pass ``validate_probe``; one that fails is dropped."""
    usable: list[Probe] = []
    for probe in probes_from_rows(rows):
        try:
            validate_probe(probe)
        except InvalidProbeError:
            logger.warning("proposed_probe_dropped", **log)
            continue
        usable.append(probe)
    return tuple(usable)


async def record_proposed_probes(
    session: AsyncSession, *, run_id: UUID, probes: tuple[Probe, ...]
) -> int:
    """Store ``probes`` on the conversation ``run_id`` was asked to write checks for. Commits.

    Returns how many were stored. One call per run: a second is refused.
    """
    run = await session.get(AgentRun, run_id)
    if (
        run is None
        or run.status not in ACTIVE_RUN_STATUSES
        or not agent_role(run.role or "developer").proposes_probes
    ):
        raise ProposedProbesError("This run cannot propose probes.")
    request = await session.scalar(
        select(AgentRequest)
        .where(
            AgentRequest.handler_run_id == run.id,
            AgentRequest.to_role == run.role,
            AgentRequest.status.in_(OPEN_AGENT_REQUEST_STATUSES),
        )
        .limit(1)
    )
    if request is None or request.session_id is None:
        raise ProposedProbesError(
            "A run proposes probes only while it answers a request; report what you checked "
            "in your summary instead."
        )
    probes = _checked(probes)

    # The row lock makes "one call per run" hold for two calls of the same batch.
    agent_session = await session.scalar(
        select(AgentSession).where(AgentSession.id == request.session_id).with_for_update()
    )
    if agent_session is None:
        raise ProposedProbesError("The conversation that asked no longer exists.")
    stored = agent_session.proposed_criteria
    if isinstance(stored, dict) and stored.get("agent_run_id") == str(run.id):
        raise ProposedProbesError(
            "You already proposed probes in this run; they cannot be changed. Finish with "
            "your summary."
        )
    agent_session.proposed_criteria = {
        "probes": probes_to_rows(probes),
        "request_id": str(request.id),
        "agent_run_id": str(run.id),
        "role": run.role,
    }
    await session.commit()
    try:
        # The run's creator is the actor, as for a command proposal. Never a probe's text.
        await AuditLogService(session).record(
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            action="agent_probes_proposed",
            target_type="agent_session",
            target_id=request.session_id,
            metadata={
                "request_id": str(request.id),
                "agent_run_id": str(run.id),
                "count": len(probes),
            },
        )
    except Exception:
        logger.exception("agent_probes_audit_failed", agent_run_id=str(run.id))
    return len(probes)


async def proposed_probes_for(
    session: AsyncSession, session_id: UUID | None
) -> ProposedProbes | None:
    """The usable probes stored on a conversation, or ``None``. Each stored probe is validated
    again and one that fails is dropped."""
    if session_id is None:
        return None
    stored = await session.scalar(
        select(AgentSession.proposed_criteria).where(AgentSession.id == session_id)
    )
    if not isinstance(stored, dict) or not isinstance(stored.get("probes"), list):
        return None
    usable = _usable(stored["probes"], session_id=str(session_id))
    if not usable:
        return None
    source = {key: str(stored[key]) for key in SOURCE_KEYS if stored.get(key)}
    return ProposedProbes(probes=usable, source=source)


async def record_workflow_probes(
    session: AsyncSession, *, run_id: UUID, probes: tuple[Probe, ...]
) -> int:
    """Store ``probes`` on the Spec Kit workflow whose QA gate ``run_id`` was started for
    (Plan 12 C4b) and move the gate ``running -> proposed``. Commits.

    Returns how many were stored. One call per run: after it the gate is no longer ``running``.
    """
    run = await session.get(AgentRun, run_id)
    if (
        run is None
        or run.status not in ACTIVE_RUN_STATUSES
        or not agent_role(run.role or "developer").proposes_probes
    ):
        raise ProposedProbesError("This run cannot propose probes.")
    probes = _checked(probes)
    # The row lock makes "one call per run" hold for two calls of the same batch.
    workflow = await session.scalar(
        select(SpecWorkflow).where(SpecWorkflow.qa_agent_run_id == run.id).with_for_update()
    )
    if workflow is None:
        raise ProposedProbesError("This run was not started to write a workflow's probes.")
    if workflow.qa_status == "proposed":
        raise ProposedProbesError(
            "You already proposed probes in this run; they cannot be changed. Finish with "
            "your summary."
        )
    if workflow.qa_status != "running":
        raise ProposedProbesError(
            "The plan changed while you worked, so these probes are no longer wanted. "
            "Nothing was stored; finish with a short summary."
        )
    workflow.qa_probes = probes_to_rows(probes)
    workflow.qa_status = "proposed"
    workflow.qa_note = None
    await session.commit()
    try:
        # The run's creator (who approved ``tasks``) is the actor. Never a probe's text.
        await AuditLogService(session).record(
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            action="spec_qa_probes_proposed",
            target_type="spec_workflow",
            target_id=workflow.id,
            metadata={"agent_run_id": str(run.id), "count": len(probes)},
        )
    except Exception:
        logger.exception("spec_qa_probes_audit_failed", agent_run_id=str(run.id))
    return len(probes)


async def record_for_run(
    session: AsyncSession, *, run_id: UUID, probes: tuple[Probe, ...]
) -> tuple[int, str]:
    """The ``propose_probes`` tool's one entry point: the writer is chosen from what the run is
    attached to, a Spec Kit workflow's gate (``"workflow"``) or a request (``"conversation"``).
    Each writer then decides for itself whether this run may write."""
    attached = await session.scalar(
        select(SpecWorkflow.id).where(SpecWorkflow.qa_agent_run_id == run_id).limit(1)
    )
    if attached is not None:
        return await record_workflow_probes(session, run_id=run_id, probes=probes), "workflow"
    return await record_proposed_probes(session, run_id=run_id, probes=probes), "conversation"


def approved_workflow_probes(workflow: SpecWorkflow) -> ProposedProbes | None:
    """The probes a person approved for ``workflow``, or ``None``. Validated again, like a
    conversation's: a stored row is not proof it was checked."""
    if workflow.qa_status != "approved" or not isinstance(workflow.qa_probes, list):
        return None
    usable = _usable(workflow.qa_probes, workflow_id=str(workflow.id))
    if not usable:
        return None
    source = {"role": "qa"}
    if workflow.qa_agent_run_id is not None:
        source["agent_run_id"] = str(workflow.qa_agent_run_id)
    return ProposedProbes(probes=usable, source=source)


DESCRIBED_PATH_CHARS = 120


def describe(probes: tuple[Probe, ...]) -> list[str]:
    """One line per probe: what is checked, never what is sent (no body, no header).

    The path is a model's text shown to people and put in a prompt: only printable characters
    (no bidi override, zero-width or line-separator characters) and a bounded length, so twenty
    probes always fit a request's result.
    """
    lines = []
    for probe in probes:
        path = "".join(char for char in probe.path if char.isprintable())
        if len(path) > DESCRIBED_PATH_CHARS:
            path = f"{path[:DESCRIBED_PATH_CHARS]}…"
        lines.append(f"- {probe.method} {path} expects {probe.expect_status}")
    return lines
