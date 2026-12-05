"""The QA gate between Spec Kit's ``tasks`` and ``implement`` (Plan 12 C4b).

With ``workspaces.qa_before_implement`` on, approving ``tasks`` starts one ``qa`` run in the
feature worktree. It proposes API probes from the spec, plan and tasks -- before any code
exists -- and the workspace owner approves them (edited or not). ``implement`` is refused until
then, and the approved probes are what its verification sends (``spec_link``).

This is a gate on the workflow row (``spec_workflows.qa_status``), not a phase: the pieces here
are the ones ``SpecKitService`` calls. Who may *write* the probes is decided in
``verification/proposed_probes.record_workflow_probes``, from the rows.
"""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid5

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import AgentFileChange, AgentRun, SpecPhase, SpecWorkflow, Workspace
from app.services.agents import AgentRoleRefusedError, AgentRunAlreadyActiveError
from app.services.budgets import BudgetExceededError
from app.services.notifications import NotificationService
from app.services.verification.probes import (
    MAX_PROBES,
    InvalidProbeError,
    probes_from_rows,
    probes_to_rows,
    validate_probe,
)

logger = structlog.get_logger(__name__)

# What the API returns in place of a probe header's value (schemas/specs.py).
HEADER_MASK = "***"
# Re-running one of these phases rewrites what the probes were written from (analyze's
# remediation edits the spec, the plan and the tasks).
REPLAN_PHASES = frozenset({"specify", "clarify", "plan", "analyze", "tasks"})
# Left on a workflow that had already implemented when its artifacts were rewritten: with a
# note, a ``none`` gate is no longer waved through (``gate_blocker``).
REPLAN_NOTE = "The spec artifacts changed after implement had run. Run QA to get new probes."
QA_POLL_SECONDS = 2.0
# A QA run only reads and proposes; well under a phase's limit.
QA_FINALIZE_TIMEOUT_SECONDS = 3600
_TERMINAL_RUN_STATUSES = ("completed", "error", "stopped")
_FINALIZER_NAMESPACE = UUID("6f0f3c1e-5a43-4a43-9d0a-5d1c4a0b7c4b")


class SpecQaError(Exception):
    pass


class SpecQaNotProposedError(SpecQaError):
    def __init__(self) -> None:
        super().__init__("There are no proposed QA probes to approve.")


class SpecQaRunningError(SpecQaError):
    def __init__(self) -> None:
        super().__init__("A QA run is already writing probes for this workflow.")


class SpecQaRunActiveError(SpecQaError):
    def __init__(self) -> None:
        super().__init__(
            "The QA run is still going. Wait for it to end, or stop it, then approve."
        )


class SpecQaStaleError(SpecQaError):
    def __init__(self) -> None:
        super().__init__("The proposed QA probes changed. Reload and review them again.")


class SpecQaImplementedError(SpecQaError):
    def __init__(self) -> None:
        super().__init__(
            "Implement already ran with the approved QA probes. Re-run the plan or the tasks "
            "to have new probes written."
        )


class InvalidQaProbesError(SpecQaError):
    """The edited list cannot be stored. The message is shown to the person approving."""


def qa_finalizer_key(workflow_id: UUID) -> UUID:
    """The ``run_registry`` key of a workflow's QA finaliser: derived, so it can never be a
    phase id (a phase finaliser's key) or an agent run id."""
    return uuid5(_FINALIZER_NAMESPACE, f"spec_qa:{workflow_id}")


def gate_blocker(
    workspace: Workspace, workflow: SpecWorkflow, implement: SpecPhase | None
) -> str | None:
    """Why ``implement`` may not run yet, or ``None``. With the option off, never a reason.

    Not retroactive: a workflow whose ``implement`` has already started and whose gate was
    never used (``none``, no note) is let through, so switching the option on blocks no work in
    flight. A note means QA was asked for and has not delivered (a failed start, a run without
    probes, artifacts rewritten after implement): that still gates.
    """
    if not workspace.qa_before_implement or workflow.qa_status == "approved":
        return None
    implemented = implement is not None and implement.agent_run_id is not None
    if workflow.qa_status == "none" and implemented and not workflow.qa_note:
        return None
    return "Phase 'implement' requires approved QA probes"


def reset(workflow: SpecWorkflow) -> None:
    """The plan or the tasks are being rewritten: probes written for the old ones gate nothing."""
    workflow.qa_status = "none"
    workflow.qa_probes = None
    workflow.qa_agent_run_id = None
    workflow.qa_note = None


def build_qa_prompt(workflow: SpecWorkflow) -> str:
    return (
        "A feature is about to be implemented in this repository from a reviewed "
        f"specification. Its artifacts are under `{workflow.spec_dir}/`: read spec.md, plan.md "
        "and tasks.md (and contracts/ when present). They say what the behaviour must be; the "
        "code for it does not exist yet.\n\n"
        "Call propose_probes once, with every API probe that will prove the finished feature: "
        "each is one HTTP request Enigma sends to the running app (method, a path starting "
        "with '/', the status it must answer, and optionally a JSON body and the JSON the "
        "answer must contain). Cover what must fail (bad input, a missing resource) as well as "
        "what must work, and use the paths and status codes the artifacts name. You may read "
        "the existing code and run the existing tests to learn how the app is served. Do not "
        "change any file: the artifacts are approved, and a changed file is reported to the "
        "person who reviews your probes before the implementation starts. If "
        "nothing in the feature can be checked over HTTP, propose nothing and say so. Finish "
        "with a short summary of what the probes check."
    )


def refusal_note(error: Exception) -> str:
    """Why a QA run was not started, for the QA card. Never an internal error's text."""
    if isinstance(error, AgentRunAlreadyActiveError):
        reason = "the workspace already has an active agent run"
    elif isinstance(error, AgentRoleRefusedError):
        reason = str(error)
    elif isinstance(error, BudgetExceededError):
        reason = "the workspace's budget is used up"
    else:
        reason = "it could not be started"
    return f"The QA run was not started: {reason}. Retry it, or switch the option off."


def apply_edits(stored: list, edits: list[dict]) -> list[dict]:
    """The probe rows to approve, from a person's edited list.

    An edit may name the proposed probe it came from (``index``); a header value that came
    back masked is then taken from that probe, so a secret never has to leave the server to be
    kept. Every probe passes ``validate_probe`` again.
    """
    if not edits or len(edits) > MAX_PROBES:
        raise InvalidQaProbesError(f"Approve between 1 and {MAX_PROBES} probes.")
    rows: list[dict] = []
    for number, edit in enumerate(edits, start=1):
        row = {key: value for key, value in edit.items() if key != "index"}
        index = edit.get("index")
        original: dict = {}
        if index is not None:
            if not isinstance(index, int) or not 0 <= index < len(stored):
                raise InvalidQaProbesError(f"Probe {number}: there is no proposed probe {index}.")
            original = stored[index] if isinstance(stored[index], dict) else {}
        if isinstance(row.get("headers"), dict):
            kept = original.get("headers") or {}
            for name, value in row["headers"].items():
                if value == HEADER_MASK and name not in kept:
                    raise InvalidQaProbesError(
                        f"Probe {number}: send the value of the '{name}' header."
                    )
            row["headers"] = {
                name: kept[name] if value == HEADER_MASK else value
                for name, value in row["headers"].items()
            }
        [probe] = probes_from_rows([row])
        try:
            validate_probe(probe)
        except InvalidProbeError as error:
            raise InvalidQaProbesError(f"Probe {number}: {error}.") from None
        rows.extend(probes_to_rows((probe,)))
    return rows


async def _await_run_terminal(
    session_maker: async_sessionmaker[AsyncSession], run_id: UUID, poll_seconds: float
) -> str:
    elapsed = 0.0
    while elapsed < QA_FINALIZE_TIMEOUT_SECONDS:
        async with session_maker() as session:
            run = await session.get(AgentRun, run_id)
            if run is None:
                return "error"
            if run.status in _TERMINAL_RUN_STATUSES:
                return run.status
        await asyncio.sleep(poll_seconds)
        elapsed += poll_seconds
    return "error"


async def _note_changed_files(session: AsyncSession, workflow_id: UUID, run_id: UUID) -> None:
    """The tool set is not a sandbox boundary (``agent_roles``): a QA run can write files, the
    approved artifacts included. Say so on the card, with the count only (the run's git-status
    delta: best effort, as in ``agent_orchestration.settle_qa``)."""
    changed = await session.scalar(
        select(func.count())
        .select_from(AgentFileChange)
        .where(AgentFileChange.agent_run_id == run_id)
    )
    if not changed:
        return
    await session.execute(
        update(SpecWorkflow)
        .where(
            SpecWorkflow.id == workflow_id,
            SpecWorkflow.qa_agent_run_id == run_id,
            SpecWorkflow.qa_status == "proposed",
        )
        .values(
            qa_note=(
                f"The QA run also changed {changed} files in the feature worktree, which it "
                "was not asked to do. Check the diff, the approved artifacts included, before "
                "you approve."
            )
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()


async def finalize_qa(
    session_maker: async_sessionmaker[AsyncSession],
    workflow_id: UUID,
    run_id: UUID,
    *,
    poll_seconds: float = QA_POLL_SECONDS,
) -> None:
    """Wait for the QA run, then settle the gate. Never raises (it runs as a bare task).

    The run's ``propose_probes`` call already moved the gate to ``proposed``; a run that ended
    without one leaves it ``running``, and that goes back to ``none`` with the reason. Every
    write is conditional on the workflow still naming this run, so a retry or a re-plan that
    happened meanwhile is never overwritten.
    """
    try:
        run_status = await _await_run_terminal(session_maker, run_id, poll_seconds)
        if run_status == "completed":
            note = "The QA run proposed no probes. Retry it, or switch the option off."
        else:
            note = (
                f"The QA run ended with status {run_status}. Retry it, or switch the option off."
            )
        async with session_maker() as session:
            await session.execute(
                update(SpecWorkflow)
                .where(
                    SpecWorkflow.id == workflow_id,
                    SpecWorkflow.qa_agent_run_id == run_id,
                    SpecWorkflow.qa_status == "running",
                )
                .values(qa_status="none", qa_note=note)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            workflow = await session.get(SpecWorkflow, workflow_id, populate_existing=True)
            if (
                workflow is None
                or workflow.qa_agent_run_id != run_id
                or workflow.qa_status != "proposed"
            ):
                return
            count = len(workflow.qa_probes or [])
            await _note_changed_files(session, workflow_id, run_id)
            await NotificationService(session).create(
                user_id=workflow.user_id,
                workspace_id=workflow.workspace_id,
                notification_type="spec_qa_proposed",
                title="QA probes need review",
                message=(
                    f"The QA role proposed {count} API probes for '{workflow.feature_name}'. "
                    "Approve them before implement can start."
                ),
            )
    except Exception:  # noqa: BLE001 - last line of defence for a bare task
        logger.exception(
            "spec_qa_finalize_failed", workflow_id=str(workflow_id), run_id=str(run_id)
        )
