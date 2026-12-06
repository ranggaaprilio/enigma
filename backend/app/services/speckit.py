"""Spec-Driven Development (SDD) orchestration.

Drives the GitHub Spec Kit pipeline
(constitution -> specify -> clarify -> plan -> analyze -> tasks -> implement) on top of the
existing agent infrastructure. Each phase is one agent run: ``SpecKitService`` assembles the
prompt from the Spec Kit command file + template + prior artifacts, runs the agent against the
sandbox (in a per-feature git worktree), then halts at ``awaiting_review`` until a human
approves. The ``implement`` phase is hard-blocked until ``plan`` and ``tasks`` are approved.

Scaffolding and git (``specify init``, ``git worktree``, commits) run directly through
``SandboxRuntime.exec`` because the agent tool sandbox blocks ``git``/``uv``/scripts. Artifact
*content* is produced by the agent (which can write into ``specs/`` and ``.specify/``).
"""

import asyncio
import json
import re
import shlex
from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.lifecycle import ServiceDrainingError, lifecycle
from app.models import (
    AgentRequest,
    AgentRun,
    AgentSession,
    PullRequest,
    SpecPhase,
    SpecWorkflow,
    User,
    VerificationRun,
    Workspace,
    WorkspaceWorktree,
)
from app.services import agent_requests, decision_log, spec_qa
from app.services.agents import ACTIVE_RUN_STATUSES, AgentService
from app.services.audit import AuditLogService
from app.services.github_client import GitHubApiError, GitHubClient, PullRequestService
from app.services.notifications import NotificationService
from app.services.repositories import (
    DEFAULT_COMMIT_AUTHOR,
    DEFAULT_COMMIT_EMAIL,
    NoChangesToCommitError,
    RepositoryService,
)
from app.services.runtime import run_registry
from app.services.sandbox import SandboxRuntime, get_sandbox_runtime
from app.services.spec_pull_request import (
    SPEC_READ_BYTES,
    build_pr_body,
    confined_read_command,
    scaffold_diff_command,
)
from app.services.verification.orchestrator import PlanCriteria, VerificationRunAlreadyActiveError
from app.services.verification.spec_link import (
    criteria_for_workflow,
    start_spec_verification,
    supersede_review_runs,
)
from app.services.workspaces import WorkspaceNotFoundError, WorkspaceSecretCipher

logger = structlog.get_logger(__name__)

# Phases, in pipeline order.
PHASE_ORDER = (
    "constitution",
    "specify",
    "clarify",
    "plan",
    "analyze",
    "tasks",
    "implement",
)
# Phases that halt for human review once their agent run completes.
REVIEW_PHASES = frozenset({"constitution", "specify", "clarify", "plan", "tasks"})
# Phases that simply complete (advisory / terminal).
TERMINAL_PHASES = frozenset({"analyze", "implement"})
# A phase may run only once these phases are approved. ``implement`` is the hard gate.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "constitution": (),
    "specify": (),
    "clarify": ("specify",),
    "plan": ("specify",),
    "analyze": ("plan",),
    "tasks": ("plan",),
    "implement": ("plan", "tasks"),
}

# `specify init` flags. Build-time network is allowed; this runs offline from bundled
# templates. NOTE: verify these flags against the installed specify-cli version
# (sandbox/Dockerfile SPEC_KIT_REF). Enigma is not one of Spec Kit's named agents, so it
# uses the bring-your-own-agent `generic` integration: plain `speckit.<phase>.md` command
# files in SPEC_KIT_COMMANDS_DIR (read into each phase prompt) and an `AGENTS.md` context
# block (appended, never replacing a repo's own AGENTS.md).
SPEC_KIT_COMMANDS_DIR = ".enigma/commands"
SPECIFY_INIT_COMMAND = (
    "specify init . --integration generic "
    f'--integration-options="--commands-dir {SPEC_KIT_COMMANDS_DIR}/" '
    "--script sh --ignore-agent-tools --force"
)

GIT_TIMEOUT_SECONDS = 120
# Upper bound for how long a phase's agent run may take before the finalizer gives up.
# Implementation runs can legitimately spend well over 30 minutes editing and validating a
# project. Keep the finalizer alive long enough for those runs instead of orphaning them while
# the provider is still producing events.
PHASE_FINALIZE_TIMEOUT_SECONDS = 7200
PHASE_POLL_INTERVAL_SECONDS = 2.0

# Spec Kit's constitution template ships with bracketed UPPER_SNAKE placeholder tokens
# (e.g. [PROJECT_NAME], [PRINCIPLE_1_NAME], [RATIFICATION_DATE]). Their presence means
# `/speckit.constitution` has not filled the file in yet, so the constitution is unratified.
# The required underscore avoids false positives on ordinary bracketed acronyms (e.g. [API]).
CONSTITUTION_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9]*_[A-Z0-9_]*\]")

_TERMINAL_RUN_STATUSES = ("completed", "error", "stopped")

# Plan 12 C8: the phases whose run gets a conversation of its own, so it can ask another role
# (``request_help``) and be continued with the answer. The others write artifacts and have
# nothing to ask for.
CONVERSATION_PHASES = frozenset({"implement"})
PHASE_STOPPED_REQUEST_RESULT = "The Spec Kit phase that asked was stopped."
PHASE_SUPERSEDED_REQUEST_RESULT = "The Spec Kit phase that asked was run again."
PHASE_TIMED_OUT_REQUEST_RESULT = "The Spec Kit phase that asked stopped waiting for the answer."
# The finaliser was replaced by a newer run of the phase: it writes nothing.
_SUPERSEDED = "superseded"


class SpecKitError(Exception):
    pass


class SpecWorkflowNotFoundError(SpecKitError):
    pass


class SpecPhaseNotFoundError(SpecKitError):
    pass


class InvalidSpecPhaseError(SpecKitError):
    pass


class SpecPhaseNotReviewableError(SpecKitError):
    pass


class SpecPhaseRequiresVerificationError(SpecKitError):
    """``implement`` is approved through its verification evidence, not directly."""

    def __init__(self) -> None:
        super().__init__("Approve the implement phase by approving its verification run")


class SpecVerificationNotConfiguredError(SpecKitError):
    def __init__(self) -> None:
        super().__init__("This workflow has no verification test command")


class InvalidArtifactPathError(SpecKitError):
    """A requested artifact path escapes the workflow's spec directory."""


class SpecGateError(SpecKitError):
    """A phase cannot run because its prerequisite phases are not approved."""


class SpecFeatureSlugConflictError(SpecKitError):
    """Another workflow already owns this feature slug (branch + ``specs/`` directory)."""


class SpecKitNotReadyError(SpecKitError):
    """The workspace is not ready for SDD (repo not cloned / init failed)."""


class SpecPhaseNotRunningError(SpecKitError):
    def __init__(self) -> None:
        super().__init__("Only a running phase can be stopped")


class SpecWorkflowNotReadyForPullRequestError(SpecKitError):
    def __init__(self) -> None:
        super().__init__("Only a completed workflow can be opened as a pull request")


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:50] or "feature"


class PhasePlan:
    """Static description of how a phase maps to an artifact + Spec Kit assets."""

    def __init__(
        self,
        *,
        command: str,
        artifact: str | None,
        template: str | None,
        inputs: tuple[str, ...],
        design_artifacts: tuple[str, ...] = (),
    ) -> None:
        self.command = command
        self.artifact = artifact
        self.template = template
        self.inputs = inputs
        # Supporting files produced alongside ``artifact`` (relative to ``spec_dir``). A trailing
        # slash marks a directory whose files are enumerated rather than a single file.
        self.design_artifacts = design_artifacts


PHASE_PLANS: dict[str, PhasePlan] = {
    "constitution": PhasePlan(
        command="speckit.constitution",
        artifact=".specify/memory/constitution.md",
        template=None,
        inputs=(),
    ),
    "specify": PhasePlan(
        command="speckit.specify",
        artifact="{spec_dir}/spec.md",
        template="spec-template.md",
        inputs=(),
    ),
    "clarify": PhasePlan(
        command="speckit.clarify",
        artifact="{spec_dir}/spec.md",
        template=None,
        inputs=("spec.md",),
    ),
    "plan": PhasePlan(
        command="speckit.plan",
        artifact="{spec_dir}/plan.md",
        template="plan-template.md",
        inputs=("spec.md",),
        design_artifacts=("research.md", "data-model.md", "contracts/", "quickstart.md"),
    ),
    "analyze": PhasePlan(
        command="speckit.analyze",
        artifact="{spec_dir}/analysis.md",
        template=None,
        inputs=("spec.md", "plan.md", "tasks.md"),
    ),
    "tasks": PhasePlan(
        command="speckit.tasks",
        artifact="{spec_dir}/tasks.md",
        template="tasks-template.md",
        inputs=("spec.md", "plan.md"),
    ),
    "implement": PhasePlan(
        command="speckit.implement",
        artifact=None,
        template=None,
        inputs=("spec.md", "plan.md", "tasks.md"),
    ),
}


class SpecKitService:
    def __init__(
        self,
        session: AsyncSession,
        session_maker: async_sessionmaker[AsyncSession],
        settings: Settings,
        runtime: SandboxRuntime | None = None,
    ) -> None:
        self.session = session
        self.session_maker = session_maker
        self.settings = settings
        self.runtime = runtime or get_sandbox_runtime()
        # Strong references to in-flight phase finalizers, so the event loop cannot
        # garbage-collect a running task out from under a workflow.
        self._finalizers: set[asyncio.Task] = set()

    # ----- public API ---------------------------------------------------------------

    async def ensure_initialized(self, workspace_id: UUID, user_id: UUID) -> None:
        workspace = await self._get_workspace(workspace_id, user_id)
        if not await self._path_exists(workspace, workspace.workspace_path, ".git"):
            raise SpecKitNotReadyError("Repository is not cloned in the workspace yet")
        # Initialized means committed, not merely present: an init or commit that failed
        # mid-way leaves an uncommitted `.specify`, which feature worktrees would not inherit.
        # `--force` makes re-running init over a partial scaffold safe.
        committed = await self.runtime.exec(
            workspace,
            "git cat-file -e HEAD:.specify",
            cwd=workspace.workspace_path,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if committed.exit_code == 0:
            return
        result = await self.runtime.exec(
            workspace,
            SPECIFY_INIT_COMMAND,
            cwd=workspace.workspace_path,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            raise SpecKitNotReadyError(
                f"specify init failed: {result.stderr or result.stdout}".strip()
            )
        # Commit the scaffold to the default branch so feature worktrees inherit it.
        repo_service = RepositoryService(
            self.session,
            WorkspaceSecretCipher(self.settings.workspace_env_encryption_key),
            self.runtime,
        )
        try:
            await repo_service.commit(workspace_id, user_id, "chore: initialize Spec Kit (SDD)")
        except NoChangesToCommitError:
            pass

    async def start_workflow(
        self,
        workspace_id: UUID,
        user_id: UUID,
        feature_name: str,
        description: str,
        *,
        verification: dict | None = None,
    ) -> SpecWorkflow:
        lifecycle.ensure_accepting_work()
        await self.ensure_initialized(workspace_id, user_id)

        # Constitution-first: only skip straight to ``specify`` when the repo already has a
        # ratified constitution; otherwise generate it first (auto-chained to specify below).
        workspace = await self._get_workspace(workspace_id, user_id)
        first_phase = "specify" if await self._constitution_ratified(workspace) else "constitution"

        # Number from the highest slug already used, not from a row count: a deleted
        # workflow would otherwise hand its number to the next feature, colliding on both
        # the branch and the `specs/<slug>` directory. Concurrent starts are caught by the
        # unique constraint on (workspace_id, feature_slug) below.
        number = await self._next_feature_number(workspace_id)
        slug = f"{number:03d}-{_slugify(feature_name)}"

        workflow = SpecWorkflow(
            workspace_id=workspace_id,
            user_id=user_id,
            feature_name=feature_name,
            feature_slug=slug,
            description=description,
            branch=slug,
            spec_dir=f"specs/{slug}",
            worktree_path=None,
            verification=verification,
            status="pending",
            current_phase=first_phase,
        )
        self.session.add(workflow)
        try:
            await self.session.flush()
            for phase_name in PHASE_ORDER:
                self.session.add(
                    SpecPhase(workflow_id=workflow.id, phase=phase_name, status="pending")
                )
            await self.session.commit()
        except IntegrityError as error:
            # Two concurrent starts raced for the same slug; the loser retries with a name.
            await self.session.rollback()
            raise SpecFeatureSlugConflictError(
                f"A workflow for '{slug}' already exists in this workspace"
            ) from error
        await self.session.refresh(workflow)

        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace_id,
            action="spec_workflow_start",
            target_type="spec_workflow",
            target_id=workflow.id,
            metadata={"feature_slug": slug, "feature_name": feature_name},
        )

        # Auto-run the first phase. When there is no ratified constitution yet this generates it
        # first; ``_finalize_phase`` then auto-chains ``specify`` once the constitution completes.
        await self.run_phase(workspace_id, workflow.id, first_phase, user_id)
        return await self.get_workflow(workspace_id, workflow.id, user_id)

    async def _next_feature_number(self, workspace_id: UUID) -> int:
        """One past the highest ``NNN-`` prefix already used in this workspace."""
        result = await self.session.execute(
            select(SpecWorkflow.feature_slug).where(
                SpecWorkflow.workspace_id == workspace_id
            )
        )
        highest = 0
        for slug in result.scalars().all():
            prefix = slug.split("-", 1)[0]
            if prefix.isdigit():
                highest = max(highest, int(prefix))
        return highest + 1

    async def run_phase(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
        feedback: str | None = None,
    ) -> SpecPhase:
        lifecycle.ensure_accepting_work()
        if phase_name not in PHASE_PLANS:
            raise InvalidSpecPhaseError(phase_name)
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, phase_name)

        await self._assert_prerequisites(workflow_id, phase_name)

        if phase_name != "constitution":
            await self._ensure_worktree(workspace, workflow)
            await self._write_feature_pointer(workspace, workflow)
        working_dir = self._working_dir(workspace, workflow, phase_name)
        plan = PHASE_PLANS[phase_name]
        artifact_path = plan.artifact.format(spec_dir=workflow.spec_dir) if plan.artifact else None

        prompt = await self._build_prompt(workspace, workflow, phase_name, working_dir, feedback)

        agent_service = AgentService(
            session=self.session,
            session_maker=self.session_maker,
            settings=self.settings,
        )
        replanning = phase_name in spec_qa.REPLAN_PHASES
        if replanning and workflow.qa_status == "running" and workflow.qa_agent_run_id:
            # Plan 12 C4b: the QA run is reading artifacts that are about to be rewritten, and
            # it holds the workspace's one agent slot.
            await agent_service.stop_active_run(workflow.qa_agent_run_id)
        conversation: dict = {}
        previous_session_id = phase.session_id
        if phase_name in CONVERSATION_PHASES:
            # Plan 12 C8: a conversation of its own for each run of the phase, so the run can
            # ask another role and the orchestrator can continue it with the answer. The
            # worktree id only labels the run's checkout (tools, git and file changes follow
            # ``working_dir``); without a registered worktree row it stays empty, as before.
            agent_session = AgentSession(
                workspace_id=workspace.id,
                user_id=user_id,
                title=f"Spec Kit: {workflow.feature_slug} - {phase_name}"[:200],
                status="active",
            )
            self.session.add(agent_session)
            await self.session.flush()
            conversation = {
                "session_id": agent_session.id,
                "worktree_id": await self._feature_worktree_id(workspace, workflow),
                "allow_requests": True,
            }
        # Propagates AgentRunAlreadyActiveError (mapped to 409 by the router) when the
        # workspace already has an active run.
        run = await agent_service.create_run(
            workspace_id, user_id, prompt, working_dir=working_dir, **conversation
        )

        stale_handlers: list[UUID] = []
        if previous_session_id is not None:
            # The phase runs again: the old conversation's request is answered nowhere.
            stale_handlers = await agent_requests.close_session_requests(
                self.session, previous_session_id, PHASE_SUPERSEDED_REQUEST_RESULT
            )
        phase.session_id = conversation.get("session_id")
        phase.status = "running"
        if replanning:
            # Probes written for the old artifacts never gate (or verify) the new ones.
            spec_qa.reset(workflow)
            implement = await self._load_phase(self.session, workflow_id, "implement")
            if implement is not None and implement.agent_run_id is not None:
                workflow.qa_note = spec_qa.REPLAN_NOTE
        phase.artifact_path = artifact_path
        phase.agent_run_id = run.id
        if feedback is not None:
            phase.attempt += 1
        workflow.status = "running"
        workflow.current_phase = phase_name
        self.session.add_all([phase, workflow])
        if phase_name == "implement":
            # The code is about to change: evidence still awaiting review no longer applies,
            # and the next completion must push again (re-adopting a still-open PR).
            await supersede_review_runs(self.session, workflow.id, include_active=True)
            workflow.pull_request_id = None
        await self.session.commit()
        await self.session.refresh(phase)
        for handler_id in stale_handlers:
            await agent_service.stop_active_run(handler_id)

        # Finalize off-request once the agent run reaches a terminal state. The task is
        # retained until it finishes; a bare `create_task` reference can be collected
        # mid-flight, silently abandoning the phase in `running`.
        task = asyncio.create_task(
            self._finalize_phase(workflow_id, phase_name, run.id, user_id)
        )
        self._finalizers.add(task)
        task.add_done_callback(self._finalizers.discard)
        # Shared with agent/command runs so a shutdown drain waits for (or cancels and sweeps)
        # the finalizer too, rather than erroring a phase whose run just finished.
        run_registry.register(phase.id, task)
        return phase

    async def approve_phase(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
    ) -> SpecPhase:
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, phase_name)
        if phase.status != "awaiting_review":
            raise SpecPhaseNotReviewableError(phase_name)
        if phase_name == "implement":
            workspace = await self._get_workspace(workspace_id, user_id)
            workflow = await self._get_workflow_row(workspace_id, workflow_id)
            if await criteria_for_workflow(self.session, workspace, workflow) is not None:
                raise SpecPhaseRequiresVerificationError
        phase.status = "approved"
        phase.reviewed_by = user_id
        phase.reviewed_at = datetime.now(UTC)
        self.session.add(phase)
        await self.session.commit()
        await self.session.refresh(phase)

        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace_id,
            action="spec_phase_approved",
            target_type="spec_phase",
            target_id=phase.id,
            metadata={"phase": phase_name, "workflow_id": workflow_id, "attempt": phase.attempt},
        )
        await NotificationService(self.session).create(
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type="spec_phase_approved",
            title="Spec phase approved",
            message=f"The '{phase_name}' phase was approved.",
        )
        if phase_name == "tasks" and workspace.qa_before_implement:
            await self._start_qa_after_tasks(workspace, workflow, user_id)
        return phase

    # ----- the QA gate before implement (Plan 12 C4b) -------------------------------

    async def _start_qa(self, workspace: Workspace, workflow: SpecWorkflow, user_id: UUID) -> None:
        """Start the workflow's QA run in the feature worktree and mark the gate ``running``.

        Raises what ``create_run`` raises (a busy workspace, a budget, a cap, no LLM), with
        nothing written.
        """
        agent_service = AgentService(
            session=self.session,
            session_maker=self.session_maker,
            settings=self.settings,
        )
        run = await agent_service.create_run(
            workspace.id,
            user_id,
            spec_qa.build_qa_prompt(workflow),
            working_dir=self._working_dir(workspace, workflow, "tasks"),
            role="qa",
            started_by_system=True,
            allow_requests=False,
        )
        workflow.qa_status = "running"
        workflow.qa_agent_run_id = run.id
        workflow.qa_probes = None
        workflow.qa_note = None
        self.session.add(workflow)
        await self.session.commit()
        # In the shared registry, like a phase finaliser, so a shutdown drain covers it.
        task = asyncio.create_task(
            spec_qa.finalize_qa(self.session_maker, workflow.id, run.id)
        )
        self._finalizers.add(task)
        task.add_done_callback(self._finalizers.discard)
        run_registry.register(spec_qa.qa_finalizer_key(workflow.id), task)

    async def _start_qa_after_tasks(
        self, workspace: Workspace, workflow: SpecWorkflow, user_id: UUID
    ) -> None:
        """``tasks`` was just approved: start QA. The approval has landed and never fails
        here; a QA run that cannot start leaves the gate ``none`` with the reason."""
        try:
            await self._start_qa(workspace, workflow, user_id)
        except Exception as error:  # noqa: BLE001 - the reason is shown on the QA card
            logger.warning(
                "spec_qa_not_started", workflow_id=str(workflow.id), error=type(error).__name__
            )
            async with self.session_maker() as session:
                await session.execute(
                    update(SpecWorkflow)
                    .where(SpecWorkflow.id == workflow.id)
                    .values(
                        qa_status="none",
                        qa_probes=None,
                        qa_agent_run_id=None,
                        qa_note=spec_qa.refusal_note(error),
                    )
                    .execution_options(synchronize_session=False)
                )
                await session.commit()

    async def retry_qa(
        self, workspace_id: UUID, workflow_id: UUID, user_id: UUID
    ) -> SpecWorkflow:
        """Start the QA run again (owner only); an earlier list is dropped.

        Approved probes that ``implement`` has already run with are kept: dropping them would
        take them out of a verification in flight. New ones come from re-running the plan or
        the tasks.
        """
        lifecycle.ensure_accepting_work()
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        if workflow.qa_status == "running":
            raise spec_qa.SpecQaRunningError
        if workflow.qa_status == "approved":
            implement = await self._load_phase(self.session, workflow_id, "implement")
            if implement is not None and implement.agent_run_id is not None:
                raise spec_qa.SpecQaImplementedError
        tasks = await self._get_phase_row(workflow_id, "tasks")
        if tasks.status != "approved":
            raise SpecGateError("QA probes are written once the 'tasks' phase is approved")
        await self._start_qa(workspace, workflow, user_id)
        await self._audit_qa(
            user_id,
            workspace_id,
            workflow_id,
            "spec_qa_retried",
            {"agent_run_id": str(workflow.qa_agent_run_id)},
        )
        return await self.get_workflow(workspace_id, workflow_id, user_id)

    async def _audit_qa(
        self, user_id: UUID, workspace_id: UUID, workflow_id: UUID, action: str, metadata: dict
    ) -> None:
        """The gate's change has committed: a failed audit write must not turn it into a 500."""
        try:
            await AuditLogService(self.session).record(
                user_id=user_id,
                workspace_id=workspace_id,
                action=action,
                target_type="spec_workflow",
                target_id=workflow_id,
                metadata=metadata,
            )
        except Exception:  # noqa: BLE001
            await self.session.rollback()
            logger.exception("spec_qa_audit_failed", action=action, workflow_id=str(workflow_id))

    async def approve_qa(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        user_id: UUID,
        probes: list[dict] | None = None,
        agent_run_id: UUID | None = None,
    ) -> SpecWorkflow:
        """Approve the proposed probes (owner only), optionally as an edited list.

        ``agent_run_id`` names the QA run whose list the person was shown; a list is written
        once per run, so a different run means they would approve probes they never saw.
        """
        await self._get_workspace(workspace_id, user_id)
        await self._get_workflow_row(workspace_id, workflow_id)
        # Locked: the QA run's own write and a re-plan's reset take the same row.
        workflow = await self.session.scalar(
            select(SpecWorkflow)
            .where(SpecWorkflow.id == workflow_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if workflow.qa_status != "proposed" or not workflow.qa_probes:
            raise spec_qa.SpecQaNotProposedError
        if agent_run_id is not None and agent_run_id != workflow.qa_agent_run_id:
            raise spec_qa.SpecQaStaleError
        qa_run_id = workflow.qa_agent_run_id
        # A run still going can still change files, and what it changed is reported on the
        # card only once it has ended (``finalize_qa``): the person approves after that.
        qa_run = await self.session.get(AgentRun, qa_run_id) if qa_run_id else None
        if qa_run is not None and qa_run.status in ACTIVE_RUN_STATUSES:
            raise spec_qa.SpecQaRunActiveError
        if probes is not None:
            workflow.qa_probes = spec_qa.apply_edits(workflow.qa_probes, probes)
        workflow.qa_status = "approved"
        count = len(workflow.qa_probes)
        self.session.add(workflow)
        await self.session.commit()
        await self._audit_qa(
            user_id,
            workspace_id,
            workflow_id,
            "spec_qa_probes_approved",
            # Counts only: a probe can carry a header.
            {
                "count": count,
                "edited": probes is not None,
                "agent_run_id": str(qa_run_id) if qa_run_id else None,
            },
        )
        return await self.get_workflow(workspace_id, workflow_id, user_id)

    async def request_changes(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
        notes: str,
    ) -> SpecPhase:
        lifecycle.ensure_accepting_work()
        await self._get_workspace(workspace_id, user_id)
        await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, phase_name, for_update=True)
        if phase.status != "awaiting_review":
            raise SpecPhaseNotReviewableError(phase_name)
        phase.status = "changes_requested"
        phase.review_notes = notes
        phase.reviewed_by = user_id
        phase.reviewed_at = datetime.now(UTC)
        self.session.add(phase)
        await self.session.commit()

        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace_id,
            action="spec_phase_changes_requested",
            target_type="spec_phase",
            target_id=phase.id,
            metadata={"phase": phase_name, "workflow_id": workflow_id},
        )
        await NotificationService(self.session).create(
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type="spec_phase_changes_requested",
            title="Spec changes requested",
            message=f"Changes were requested on the '{phase_name}' phase; re-running.",
        )
        # Re-run the phase with the reviewer's feedback folded into the prompt.
        return await self.run_phase(
            workspace_id, workflow_id, phase_name, user_id, feedback=notes
        )

    async def get_open_questions(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        user_id: UUID,
    ) -> list[dict]:
        """Read the structured open questions produced by the latest ``analyze`` run."""
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        return await self._read_open_questions(workspace, workflow)

    async def submit_analyze_answers(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        user_id: UUID,
        answers: list[dict[str, str]],
    ) -> SpecPhase:
        """Fold the developer's answers into a remediation re-run of ``analyze``.

        The re-run edits spec.md/plan.md/tasks.md to resolve each answered finding, then
        regenerates analysis.md + open-questions.json (advisory: it never gates ``implement``).
        """
        lifecycle.ensure_accepting_work()
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, "analyze")
        if phase.status != "awaiting_review":
            raise SpecPhaseNotReviewableError("analyze")

        questions = await self._read_open_questions(workspace, workflow)
        feedback = self._format_analyze_feedback(answers, questions)

        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace_id,
            action="spec_analyze_answered",
            target_type="spec_phase",
            target_id=phase.id,
            metadata={"workflow_id": workflow_id, "answered": len(answers)},
        )
        await NotificationService(self.session).create(
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type="spec_analyze_answered",
            title="Analyze answers submitted",
            message="Re-running 'analyze' to apply your answers.",
        )
        # Re-run analyze with the answers folded into the prompt as remediation feedback.
        return await self.run_phase(
            workspace_id, workflow_id, "analyze", user_id, feedback=feedback
        )

    @staticmethod
    def _format_analyze_feedback(
        answers: list[dict[str, str]], questions: list[dict]
    ) -> str:
        by_id = {str(q.get("id")): q for q in questions}
        lines = []
        for answer in answers:
            qid = str(answer.get("id", "")).strip()
            text = str(answer.get("answer", "")).strip()
            if not qid or not text:
                continue
            summary = str(by_id.get(qid, {}).get("summary", "")).strip()
            prefix = f"[{qid}] {summary}".strip()
            lines.append(f"- {prefix} → Answer: {text}")
        header = "Developer answers to the open questions from the previous analysis:\n\n"
        return header + "\n".join(lines)

    async def list_workflows(self, workspace_id: UUID, user_id: UUID) -> list[SpecWorkflow]:
        await self._get_workspace(workspace_id, user_id)
        result = await self.session.execute(
            select(SpecWorkflow)
            .options(selectinload(SpecWorkflow.phases))
            .where(SpecWorkflow.workspace_id == workspace_id)
            .order_by(SpecWorkflow.created_at.desc())
        )
        workflows = list(result.scalars().all())
        for workflow in workflows:
            workflow.phases.sort(key=lambda p: PHASE_ORDER.index(p.phase))
        await self._attach_phase_totals(workflows)
        return workflows

    async def get_workflow(
        self, workspace_id: UUID, workflow_id: UUID, user_id: UUID
    ) -> SpecWorkflow:
        await self._get_workspace(workspace_id, user_id)
        result = await self.session.execute(
            select(SpecWorkflow)
            .options(selectinload(SpecWorkflow.phases))
            .where(
                SpecWorkflow.id == workflow_id,
                SpecWorkflow.workspace_id == workspace_id,
            )
        )
        workflow = result.scalar_one_or_none()
        if workflow is None:
            raise SpecWorkflowNotFoundError
        workflow.phases.sort(key=lambda p: PHASE_ORDER.index(p.phase))
        await self._attach_phase_totals([workflow])
        return workflow

    async def _attach_phase_totals(self, workflows: list[SpecWorkflow]) -> None:
        """Plan 12 C8: each phase's token and cost totals for its current attempt, set on the
        loaded rows for the response. A phase with a conversation counts every run of it plus
        the handler runs of its requests (they worked for the phase too); any other phase
        counts its run. Earlier attempts (re-runs, *Request changes*) are not included."""
        phases = [phase for workflow in workflows for phase in workflow.phases]
        session_ids = {phase.session_id for phase in phases if phase.session_id is not None}
        run_ids = {
            phase.agent_run_id
            for phase in phases
            if phase.session_id is None and phase.agent_run_id is not None
        }
        totals: dict[UUID, tuple[int | None, float | None]] = {}

        def add(key: UUID, tokens: int | None, cost: object) -> None:
            old_tokens, old_cost = totals.get(key, (None, None))
            if tokens is not None:
                old_tokens = (old_tokens or 0) + int(tokens)
            if cost is not None:
                old_cost = (old_cost or 0.0) + float(cost)
            totals[key] = (old_tokens, old_cost)

        sums = (func.sum(AgentRun.tokens_used), func.sum(AgentRun.estimated_cost))
        if session_ids:
            own = await self.session.execute(
                select(AgentRun.session_id, *sums)
                .where(AgentRun.session_id.in_(session_ids))
                .group_by(AgentRun.session_id)
            )
            handled = await self.session.execute(
                select(AgentRequest.session_id, *sums)
                .join(AgentRun, AgentRun.id == AgentRequest.handler_run_id)
                .where(AgentRequest.session_id.in_(session_ids))
                .group_by(AgentRequest.session_id)
            )
            for key, tokens, cost in [*own.all(), *handled.all()]:
                add(key, tokens, cost)
        if run_ids:
            single = await self.session.execute(
                select(AgentRun.id, AgentRun.tokens_used, AgentRun.estimated_cost).where(
                    AgentRun.id.in_(run_ids)
                )
            )
            for key, tokens, cost in single.all():
                add(key, tokens, cost)
        for phase in phases:
            key = phase.session_id or phase.agent_run_id
            tokens, cost = totals.get(key, (None, None)) if key is not None else (None, None)
            phase.tokens_used = tokens
            phase.estimated_cost = cost

    async def read_artifact(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
        rel_path: str | None = None,
    ) -> tuple[str | None, str]:
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, phase_name)
        working_dir = self._working_dir(workspace, workflow, phase_name)
        if rel_path is not None:
            target = self._validate_spec_path(workflow, rel_path)
            content = await self._read_file(workspace, working_dir, target)
            return target, content or ""
        if not phase.artifact_path:
            return None, ""
        content = await self._read_file(workspace, working_dir, phase.artifact_path)
        return phase.artifact_path, content or ""

    async def list_phase_artifacts(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
    ) -> list[tuple[str, str]]:
        """Return ``(display_name, path)`` for every artifact file a phase has produced.

        For ``plan`` this includes the primary ``plan.md`` plus whichever design files exist
        (``research.md``, ``data-model.md``, ``contracts/*``, ``quickstart.md``). Other phases
        return their single artifact (when present).
        """
        if phase_name not in PHASE_PLANS:
            raise InvalidSpecPhaseError(phase_name)
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        plan = PHASE_PLANS[phase_name]
        working_dir = self._working_dir(workspace, workflow, phase_name)

        items: list[tuple[str, str]] = []
        primary = plan.artifact.format(spec_dir=workflow.spec_dir) if plan.artifact else None
        if primary and await self._path_exists(workspace, working_dir, primary):
            items.append((primary.rsplit("/", 1)[-1], primary))

        for design in plan.design_artifacts:
            if design.endswith("/"):
                sub = design.rstrip("/")
                rel_dir = f"{workflow.spec_dir}/{sub}"
                for name in await self._list_dir(workspace, working_dir, rel_dir):
                    items.append((f"{sub}/{name}", f"{rel_dir}/{name}"))
            else:
                rel = f"{workflow.spec_dir}/{design}"
                if await self._path_exists(workspace, working_dir, rel):
                    items.append((design, rel))
        return items

    # ----- worktree + prompt helpers -----------------------------------------------

    def _working_dir(
        self, workspace: Workspace, workflow: SpecWorkflow, phase_name: str
    ) -> str:
        # Constitution is repo-level and lives in the base tree; every feature phase runs
        # in the feature worktree (falling back to the base tree if not created yet).
        if phase_name == "constitution":
            return workspace.workspace_path
        return workflow.worktree_path or workspace.workspace_path

    async def _feature_worktree_id(
        self, workspace: Workspace, workflow: SpecWorkflow
    ) -> UUID | None:
        """The registered row of the feature worktree, if any: Spec Kit's ``git worktree add``
        writes none (gotcha 35), so it is matched by path, like the verification app runner."""
        if not workflow.worktree_path:
            return None
        return await self.session.scalar(
            select(WorkspaceWorktree.id)
            .where(
                WorkspaceWorktree.workspace_id == workspace.id,
                WorkspaceWorktree.path == workflow.worktree_path,
            )
            .limit(1)
        )

    async def _ensure_worktree(self, workspace: Workspace, workflow: SpecWorkflow) -> None:
        if workflow.worktree_path:
            return
        slug = workflow.feature_slug
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            raise SpecKitError(f"Unsafe feature slug: {slug}")
        # Ensure the managed worktrees/ dir exists (sibling to the base clone).
        await self.runtime.exec(
            workspace, "mkdir -p ../worktrees", cwd=workspace.workspace_path
        )
        result = await self._run_git(
            workspace,
            ["worktree", "add", f"../worktrees/{slug}", "-b", workflow.branch,
             workspace.default_branch],
            cwd=workspace.workspace_path,
        )
        if result.exit_code != 0:
            raise SpecKitError(
                f"git worktree add failed: {result.stderr or result.stdout}".strip()
            )
        workflow.worktree_path = f"worktrees/{slug}"
        self.session.add(workflow)
        await self.session.commit()
        await self.session.refresh(workflow)

    async def _write_feature_pointer(self, workspace: Workspace, workflow: SpecWorkflow) -> None:
        # Spec Kit scripts (check-prerequisites.sh) resolve the active feature from
        # .specify/feature.json, which `create-new-feature.sh` normally writes. We create the
        # branch/worktree ourselves, so write it here. It is per-checkout state, so it goes in
        # git's info/exclude (shared by all worktrees) rather than being committed, which would
        # conflict across feature branches and leave a stale pointer on the default branch.
        pointer = json.dumps({"feature_directory": workflow.spec_dir})
        script = (
            "mkdir -p .specify && "
            f"printf '%s\\n' {shlex.quote(pointer)} > .specify/feature.json && "
            'exclude="$(git rev-parse --git-path info/exclude)" && '
            'mkdir -p "$(dirname "$exclude")" && '
            "{ grep -qxF .specify/feature.json \"$exclude\" 2>/dev/null || "
            "echo .specify/feature.json >> \"$exclude\"; }"
        )
        result = await self.runtime.exec(
            workspace,
            f"sh -c {shlex.quote(script)}",
            cwd=self._working_dir(workspace, workflow, "specify"),
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            raise SpecKitError(
                f"writing .specify/feature.json failed: {result.stderr or result.stdout}".strip()
            )

    async def _build_prompt(
        self,
        workspace: Workspace,
        workflow: SpecWorkflow,
        phase_name: str,
        working_dir: str,
        feedback: str | None,
    ) -> str:
        plan = PHASE_PLANS[phase_name]
        artifact_path = plan.artifact.format(spec_dir=workflow.spec_dir) if plan.artifact else None

        command_doc = await self._read_guidance(workspace, working_dir, plan.command)
        template_doc = None
        if plan.template:
            template_doc = await self._read_file(
                workspace, working_dir, f".specify/templates/{plan.template}"
            )

        sections: list[str] = [
            f"You are executing the '{phase_name}' phase of a Spec-Driven Development "
            "workflow based on the GitHub Spec Kit. Produce the artifact for this phase only.",
            f"Feature: {workflow.feature_name}\n\nDescription:\n{workflow.description}",
        ]
        if command_doc:
            sections.append(
                "Spec Kit guidance for this phase (adapt it for non-interactive execution; "
                "do NOT run scripts or git):\n\n" + command_doc.strip()
            )
        if template_doc:
            sections.append("Use this template structure:\n\n" + template_doc.strip())

        for input_name in plan.inputs:
            prior = await self._read_file(
                workspace, working_dir, f"{workflow.spec_dir}/{input_name}"
            )
            if prior:
                sections.append(f"Existing {input_name}:\n\n{prior.strip()}")

        if feedback:
            sections.append(
                "A reviewer requested changes. Address this feedback and regenerate the "
                f"artifact:\n\n{feedback.strip()}"
            )

        if phase_name == "plan":
            sections.append(self._plan_output_instructions(workflow.spec_dir))
        elif phase_name == "analyze":
            sections.append(
                self._analyze_output_instructions(workflow.spec_dir, feedback is not None)
            )
        elif artifact_path:
            sections.append(
                "When finished, write the COMPLETE artifact to the file "
                f"`{artifact_path}` using the write_file tool. Do not run git or shell "
                "scripts; only read and write files. Output only the artifact content to the file."
            )
        else:
            if self.settings.agent_command_deny_dangerous:
                sections.append(
                    "Implement the tasks by editing files in this worktree using the available "
                    "tools (read_file, write_file, apply_patch, search_code). Do NOT run git and "
                    "do NOT attempt to install dependencies, build, or run tests via shell "
                    "commands — package managers (`npm`, `pnpm`, `yarn`, `uv`), `git`, and shell "
                    "control operators (`;`, `&&`, `||`, `|`, redirections, backticks) are all "
                    "blocked by the sandbox and will fail. Only read and write files; the platform "
                    "will handle installing dependencies, running tests, and committing changes."
                )
            else:
                sections.append(
                    "Implement the tasks by editing files in this worktree. You may use "
                    "run_command without command restrictions to install dependencies and run "
                    "focused builds or tests. Do not commit changes; the platform commits them "
                    "after the run completes."
                )
        return "\n\n---\n\n".join(sections)

    @staticmethod
    def _plan_output_instructions(spec_dir: str) -> str:
        """Mirror Spec Kit's /plan Phase 0 + Phase 1: emit the full design set, not just plan.md."""
        return (
            "Produce the full GitHub Spec Kit plan design set, writing each file with the "
            "write_file tool. Do NOT run git or shell scripts; only read and write files.\n"
            f"1. `{spec_dir}/plan.md` — the completed implementation plan (fill the template "
            "above).\n"
            f"2. Phase 0 — `{spec_dir}/research.md`: for every unknown or clarification in the "
            "plan's Technical Context, record `Decision:` / `Rationale:` / `Alternatives "
            "considered:`.\n"
            f"3. Phase 1 — `{spec_dir}/data-model.md`: entities, fields, relationships, validation "
            "rules, and state transitions extracted from the spec.\n"
            f"4. Phase 1 — contract files under `{spec_dir}/contracts/` (one file per interface, "
            "e.g. OpenAPI/JSON Schema for APIs, command schemas for CLIs). Create this directory "
            "ONLY if the feature exposes external interfaces; skip it for purely internal "
            "features.\n"
            f"5. Phase 1 — `{spec_dir}/quickstart.md`: runnable validation steps that prove the "
            "feature end-to-end (prerequisites, setup, commands, expected outcomes). Reference the "
            "contracts and data model instead of duplicating them; do not include full "
            "implementation code.\n"
            "Write the complete content of each file; do not output the artifacts in chat."
        )

    @staticmethod
    def _analyze_output_instructions(spec_dir: str, remediating: bool) -> str:
        """Emit both the human report and a machine-readable open-questions list."""
        base = (
            "Cross-check spec.md, plan.md, and tasks.md for issues and write TWO files with the "
            "write_file tool (do NOT run git or shell scripts):\n"
            f"1. `{spec_dir}/analysis.md` — a human-readable report: a findings table with columns "
            "ID | Category | Severity | Location(s) | Summary | Recommendation, plus a coverage "
            "summary and metrics.\n"
            f"2. `{spec_dir}/open-questions.json` — a JSON array (machine-readable) where each "
            'item is `{"id": "A1", "category": "Ambiguity", "severity": "HIGH", "location": '
            '"spec.md:L20", "summary": "...", "recommendation": "..."}`. Category is one of '
            "Duplication, Ambiguity, Underspecification, Constitution, Coverage, Inconsistency. "
            "Severity is one of CRITICAL, HIGH, MEDIUM, LOW. Use the SAME ids as the report table. "
            "Write `[]` (an empty array) if there are no open questions.\n"
            "If you need to validate the JSON, run a SINGLE command with no shell control "
            "operators (`;`, `&&`, `||`, `|`, redirections, or backticks) — e.g. `python -m "
            f"json.tool {spec_dir}/open-questions.json`. Shell control operators "
            "are blocked by the sandbox and will cause the run to fail."
        )
        if remediating:
            base += (
                "\n\nThe feedback above contains the developer's answers to specific findings. "
                "First EDIT the relevant artifacts (spec.md, plan.md, and/or tasks.md) to resolve "
                "each answered finding, then regenerate analysis.md and open-questions.json so the "
                "resolved findings are removed and only remaining or newly discovered ones are "
                "listed."
            )
        return base

    # ----- finalizer ----------------------------------------------------------------

    async def _finalize_phase(
        self,
        workflow_id: UUID,
        phase_name: str,
        run_id: UUID,
        user_id: UUID,
        run_status: str | None = None,
    ) -> None:
        """Fire-and-forget finalizer wrapper: never let an exception escape.

        ``_finalize_phase_inner`` commits the phase artifact before writing any status, so a
        real failure there (``git commit`` blocked by an index lock, a hook or a missing
        identity; a Daytona error) used to propagate out of a discarded task. The only trace
        was an "exception never retrieved" warning while ``phase.status`` and
        ``workflow.status`` stayed ``running`` — the UI then spun forever with no error and no
        notification. Record the failure the same way a non-completed run does instead.
        """
        try:
            await self._finalize_phase_inner(
                workflow_id, phase_name, run_id, user_id, run_status=run_status
            )
        except Exception as error:  # noqa: BLE001 - last line of defence for a bare task
            logger.exception(
                "spec_phase_finalize_failed",
                workflow_id=str(workflow_id),
                phase=phase_name,
                run_id=str(run_id),
            )
            await self._mark_phase_failed(
                workflow_id, phase_name, user_id, str(error), run_id=run_id
            )

    async def _mark_phase_failed(
        self,
        workflow_id: UUID,
        phase_name: str,
        user_id: UUID,
        detail: str,
        *,
        run_id: UUID | None = None,
    ) -> None:
        """Put a phase (and its workflow) into ``error`` and tell the user why."""
        try:
            async with self.session_maker() as session:
                workflow = await session.get(SpecWorkflow, workflow_id)
                phase = await self._load_phase(session, workflow_id, phase_name)
                if workflow is None or phase is None:
                    return
                if run_id is not None and not await self._finaliser_owns(session, phase, run_id):
                    return
                phase.status = "error"
                workflow.status = "error"
                session.add_all([phase, workflow])
                await session.commit()
                await self._notify_and_audit(
                    session,
                    workspace_id=workflow.workspace_id,
                    user_id=user_id,
                    action="spec_phase_error",
                    phase=phase,
                    notification_type="spec_phase_error",
                    title="Spec phase failed",
                    message=f"The '{phase_name}' phase could not be finalized: {detail}",
                )
        except Exception:  # noqa: BLE001 - nothing left to escalate to
            logger.exception(
                "spec_phase_error_record_failed",
                workflow_id=str(workflow_id),
                phase=phase_name,
            )

    async def _finalize_phase_inner(
        self,
        workflow_id: UUID,
        phase_name: str,
        run_id: UUID,
        user_id: UUID,
        run_status: str | None = None,
    ) -> None:
        detail: str | None = None
        if run_status is None:
            run_id, run_status, detail = await self._follow_phase_runs(
                workflow_id, phase_name, run_id
            )
        if run_status == _SUPERSEDED:
            return
        async with self.session_maker() as session:
            workflow = await session.get(SpecWorkflow, workflow_id)
            phase = await self._load_phase(session, workflow_id, phase_name)
            if workflow is None or phase is None:
                return
            if phase.status != "running" or (
                phase.agent_run_id is not None and phase.agent_run_id != run_id
            ):
                # Plan 12 C8: the phase was stopped, or run again (that run's finaliser owns
                # it), meanwhile.
                return
            workspace = await session.get(Workspace, workflow.workspace_id)
            if workspace is None:
                return

            if run_status != "completed":
                phase.status = "error"
                workflow.status = "error"
                session.add_all([phase, workflow])
                await session.commit()
                await self._notify_and_audit(
                    session,
                    workspace_id=workflow.workspace_id,
                    user_id=user_id,
                    action="spec_phase_error",
                    phase=phase,
                    notification_type="spec_phase_error",
                    title="Spec phase failed",
                    message=detail or f"The '{phase_name}' phase ended with status {run_status}.",
                )
                return

            await self._commit_phase_artifact(session, workspace, workflow, phase_name, user_id)

            # Constitution-first fresh start: the constitution was auto-generated and ``specify``
            # has not run yet. Complete it without review and auto-chain ``specify`` below. A
            # manual re-run of constitution later (specify no longer pending) is unaffected and
            # still halts for review like any other REVIEW_PHASE.
            auto_chain_specify = False
            if phase_name == "constitution":
                specify_phase = await self._load_phase(session, workflow_id, "specify")
                auto_chain_specify = (
                    specify_phase is not None and specify_phase.status == "pending"
                )
            ws_id = workflow.workspace_id
            verify_criteria: PlanCriteria | None = None

            if auto_chain_specify:
                phase.status = "completed"
                workflow.status = "running"
            elif phase_name in REVIEW_PHASES:
                phase.status = "awaiting_review"
                workflow.status = "awaiting_review"
            elif phase_name == "analyze":
                # Advisory: halt for answers only while open questions remain; never gate
                # ``implement`` (analyze is absent from PREREQUISITES["implement"]).
                if await self._read_open_questions(workspace, workflow):
                    phase.status = "awaiting_review"
                    workflow.status = "awaiting_review"
                else:
                    phase.status = "completed"
                    workflow.status = "running"
            elif phase_name == "implement" and (
                verify_criteria := await criteria_for_workflow(session, workspace, workflow)
            ):
                # Self-test before the workflow can complete: the evidence is the gate.
                phase.status = "awaiting_review"
                workflow.status = "awaiting_review"
            else:
                phase.status = "completed"
                workflow.status = "completed" if phase_name == "implement" else "running"
            session.add_all([phase, workflow])
            await session.commit()

            if phase_name == "implement" and phase.status == "awaiting_review":
                await self._start_implement_verification(
                    session, workflow, phase, user_id, verify_criteria
                )
                return

            if phase.status == "awaiting_review":
                await self._notify_and_audit(
                    session,
                    workspace_id=workflow.workspace_id,
                    user_id=user_id,
                    action="spec_phase_awaiting_review",
                    phase=phase,
                    notification_type="spec_phase_awaiting_review",
                    title="Spec phase needs review",
                    message=f"The '{phase_name}' phase is ready for review.",
                )
            else:
                await self._notify_and_audit(
                    session,
                    workspace_id=workflow.workspace_id,
                    user_id=user_id,
                    action="spec_phase_completed",
                    phase=phase,
                    notification_type="spec_phase_completed",
                    title="Spec phase completed",
                    message=f"The '{phase_name}' phase completed.",
                )

        # Auto-chain: now that the constitution is in place, generate spec.md. Runs on a fresh
        # session/service because the request session is long gone; the constitution's agent run
        # is already terminal, so specify won't trip the one-active-run guard.
        if auto_chain_specify:
            async with self.session_maker() as chain_session:
                chained = SpecKitService(
                    chain_session,
                    self.session_maker,
                    self.settings,
                    self.runtime,
                )
                try:
                    await chained.run_phase(ws_id, workflow_id, "specify", user_id)
                except ServiceDrainingError:
                    # A deploy is in progress: specify stays pending for the user to start,
                    # which is a deferral, not a failure worth an error notification.
                    logger.info("spec_auto_chain_deferred_by_drain", workflow_id=str(workflow_id))
                except Exception:  # noqa: BLE001 - best-effort chain in a fire-and-forget task
                    workflow_row = await chain_session.get(SpecWorkflow, workflow_id)
                    specify_row = await self._load_phase(chain_session, workflow_id, "specify")
                    if workflow_row is not None:
                        workflow_row.status = "error"
                        chain_session.add(workflow_row)
                    if specify_row is not None:
                        specify_row.status = "error"
                        chain_session.add(specify_row)
                    await chain_session.commit()
                    if specify_row is not None:
                        await self._notify_and_audit(
                            chain_session,
                            workspace_id=ws_id,
                            user_id=user_id,
                            action="spec_phase_error",
                            phase=specify_row,
                            notification_type="spec_phase_error",
                            title="Spec phase failed",
                            message="Failed to auto-start the 'specify' phase after the "
                            "constitution was generated.",
                        )

    @staticmethod
    async def _finaliser_owns(session: AsyncSession, phase: SpecPhase, run_id: UUID) -> bool:
        """Plan 12 C8: whether the finaliser started for ``run_id`` still owns the phase: the
        phase runs, on that run or on a later run of the same conversation (not a re-run's)."""
        if phase.status != "running":
            return False
        if phase.agent_run_id is None or phase.agent_run_id == run_id:
            return True
        run = await session.get(AgentRun, run_id)
        return run is not None and run.session_id is not None and run.session_id == phase.session_id

    async def _follow_phase_runs(
        self, workflow_id: UUID, phase_name: str, run_id: UUID
    ) -> tuple[UUID, str, str | None]:
        """Wait for the run that really ends the phase: ``(run_id, status, detail)``.

        Plan 12 C8: a run that completed after leaving a request has not finished the phase.
        Wait until the orchestrator delivered the answer, move the phase to the run that
        continues the conversation, and wait for that one; only a completion that left no
        request ends the phase. ``detail`` explains an error the run's status does not.
        """
        while True:
            run_status = await self._await_run_terminal(run_id)
            if run_status != "completed":
                return run_id, run_status, None
            async with self.session_maker() as session:
                request = await session.scalar(
                    select(AgentRequest)
                    .where(AgentRequest.from_run_id == run_id)
                    .order_by(AgentRequest.created_at.desc())
                    .limit(1)
                )
            if request is None:
                return run_id, run_status, None
            answered = await self._await_answer(request.id)
            if answered is None:
                await self._close_phase_conversation(
                    request.session_id, PHASE_TIMED_OUT_REQUEST_RESULT
                )
                return run_id, "error", (
                    f"The '{phase_name}' phase stopped waiting for its request to the "
                    f"{request.to_role} role."
                )
            request_status, answer_run_id = answered
            if answer_run_id is None:
                # Never the need or the result: both are agent text.
                return run_id, "error", (
                    f"The '{phase_name}' phase ended: its request to the {request.to_role} "
                    f"role ended {request_status} and its conversation was not continued."
                )
            if not await self._move_phase_run(workflow_id, phase_name, run_id, answer_run_id):
                return run_id, _SUPERSEDED, None
            run_id = answer_run_id

    async def _await_answer(self, request_id: UUID) -> tuple[str, UUID | None] | None:
        """``(status, answer_run_id)`` once the request was answered; ``None`` on timeout."""
        elapsed = 0.0
        while elapsed < PHASE_FINALIZE_TIMEOUT_SECONDS:
            async with self.session_maker() as session:
                request = await session.get(AgentRequest, request_id)
                if request is None:
                    return "failed", None
                if request.answered_at is not None:
                    return request.status, request.answer_run_id
            await asyncio.sleep(PHASE_POLL_INTERVAL_SECONDS)
            elapsed += PHASE_POLL_INTERVAL_SECONDS
        return None

    async def _move_phase_run(
        self, workflow_id: UUID, phase_name: str, from_run_id: UUID, to_run_id: UUID
    ) -> bool:
        """Point the phase at the run that continues its conversation, under the phase-row
        lock the approval and *Request changes* take. ``False`` when the phase no longer runs
        ``from_run_id`` (stopped, swept or run again)."""
        async with self.session_maker() as session:
            phase = await session.scalar(
                select(SpecPhase)
                .where(SpecPhase.workflow_id == workflow_id, SpecPhase.phase == phase_name)
                .with_for_update()
            )
            if phase is None or phase.status != "running" or phase.agent_run_id != from_run_id:
                return False
            phase.agent_run_id = to_run_id
            await session.commit()
        return True

    async def _close_phase_conversation(self, session_id: UUID | None, result: str) -> None:
        """End the conversation's requests unanswered and stop the handlers working on them."""
        if session_id is None:
            return
        async with self.session_maker() as session:
            handlers = await agent_requests.close_session_requests(session, session_id, result)
            await session.commit()
            agent_service = AgentService(
                session=session, session_maker=self.session_maker, settings=self.settings
            )
            for handler_id in handlers:
                await agent_service.stop_active_run(handler_id)

    async def stop_phase(
        self, workspace_id: UUID, workflow_id: UUID, phase_name: str, user_id: UUID
    ) -> SpecPhase:
        """Plan 12 C8: stop a running phase. It ends ``error`` here, under the phase-row lock,
        so a finaliser about to move the phase to a continuation run finds it no longer
        running. Its open request ends unanswered; the handler, the phase's run and any active
        run of its conversation are stopped."""
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, phase_name, for_update=True)
        if phase.status != "running":
            raise SpecPhaseNotRunningError
        handlers: list[UUID] = []
        to_stop: list[UUID] = [phase.agent_run_id] if phase.agent_run_id else []
        if phase.session_id is not None:
            handlers = await agent_requests.close_session_requests(
                self.session, phase.session_id, PHASE_STOPPED_REQUEST_RESULT
            )
            # A continuation the orchestrator started that the phase has not moved to yet.
            to_stop += list(
                await self.session.scalars(
                    select(AgentRun.id).where(
                        AgentRun.session_id == phase.session_id,
                        AgentRun.status.in_(ACTIVE_RUN_STATUSES),
                    )
                )
            )
        phase.status = "error"
        workflow.status = "error"
        self.session.add_all([phase, workflow])
        await self.session.commit()
        # Recorded before the stops, so a stop that fails still leaves its trace.
        await self._notify_and_audit(
            self.session,
            workspace_id=workspace.id,
            user_id=user_id,
            action="spec_phase_stopped",
            phase=phase,
            notification_type="spec_phase_error",
            title="Spec phase stopped",
            message=f"The '{phase_name}' phase was stopped.",
        )
        agent_service = AgentService(
            session=self.session, session_maker=self.session_maker, settings=self.settings
        )
        for run_id in dict.fromkeys([*handlers, *to_stop]):
            await agent_service.stop_active_run(run_id)
        await self.session.refresh(phase)
        return phase

    async def _await_run_terminal(self, run_id: UUID) -> str:
        elapsed = 0.0
        while elapsed < PHASE_FINALIZE_TIMEOUT_SECONDS:
            async with self.session_maker() as session:
                run = await session.get(AgentRun, run_id)
                if run is None:
                    return "error"
                if run.status in _TERMINAL_RUN_STATUSES:
                    return run.status
            await asyncio.sleep(PHASE_POLL_INTERVAL_SECONDS)
            elapsed += PHASE_POLL_INTERVAL_SECONDS
        return "error"

    async def _commit_phase_artifact(
        self,
        session: AsyncSession,
        workspace: Workspace,
        workflow: SpecWorkflow,
        phase_name: str,
        user_id: UUID,
    ) -> None:
        working_dir = self._working_dir(workspace, workflow, phase_name)
        name, email = await self._commit_identity(session, user_id)
        message = f"spec({workflow.feature_slug}): {phase_name}"

        await self.runtime.exec(workspace, "git add -A", cwd=working_dir,
                                timeout=GIT_TIMEOUT_SECONDS)
        commit = await self._run_git(
            workspace,
            ["-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-m", message],
            cwd=working_dir,
        )
        # A no-op commit (nothing changed) is not an error for our purposes.
        if commit.exit_code != 0 and "nothing to commit" not in (
            commit.stdout + commit.stderr
        ).lower():
            raise SpecKitError(
                f"git commit failed: {commit.stderr or commit.stdout}".strip()
            )

    # ----- low-level helpers --------------------------------------------------------

    @staticmethod
    async def _commit_identity(session: AsyncSession, user_id: UUID) -> tuple[str, str]:
        user = await session.get(User, user_id)
        name = (
            user.name if user and user.name else (user.email if user else DEFAULT_COMMIT_AUTHOR)
        ) or DEFAULT_COMMIT_AUTHOR
        email = user.email if user else DEFAULT_COMMIT_EMAIL
        return name, email

    async def _run_git(self, workspace: Workspace, args: list[str], *, cwd: str):
        command = "git " + " ".join(shlex.quote(arg) for arg in args)
        return await self.runtime.exec(
            workspace, command, cwd=cwd, timeout=GIT_TIMEOUT_SECONDS
        )

    async def _read_guidance(self, workspace: Workspace, cwd: str, command: str) -> str | None:
        """The Spec Kit command doc for a phase (``command`` is e.g. ``speckit.plan``).

        Current scaffolds hold it in SPEC_KIT_COMMANDS_DIR; repositories initialised before
        the switch to the generic integration keep Spec Kit's Claude layouts (skills, or the
        older commands), which are already committed there, so those are read as fallbacks.
        """
        skill = command.replace(".", "-")
        for rel_path in (
            f"{SPEC_KIT_COMMANDS_DIR}/{command}.md",
            f".claude/skills/{skill}/SKILL.md",
            f".claude/commands/{command}.md",
        ):
            doc = await self._read_file(workspace, cwd, rel_path)
            if doc:
                return doc
        logger.warning("spec_kit_guidance_missing", command=command)
        return None

    async def _read_file(self, workspace: Workspace, cwd: str, rel_path: str) -> str | None:
        result = await self.runtime.exec(
            workspace,
            f"cat {shlex.quote(rel_path)}",
            cwd=cwd,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            return None
        return result.stdout

    async def _count_scaffold_files(self, workspace: Workspace, workflow: SpecWorkflow) -> int:
        """Spec Kit scaffold files the branch carries that the remote base does not have."""
        result = await self.runtime.exec(
            workspace,
            scaffold_diff_command(workspace.default_branch or "main"),
            cwd=workflow.worktree_path,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            return 0  # no remote ref to compare with: say nothing rather than guess
        return sum(1 for line in (result.stdout or "").splitlines() if line.strip())

    async def _read_spec_excerpt(
        self, workspace: Workspace, workflow: SpecWorkflow
    ) -> str | None:
        """The start of ``spec.md``, refused if it resolves outside the worktree."""
        result = await self.runtime.exec(
            workspace,
            confined_read_command(f"{workflow.spec_dir}/spec.md", SPEC_READ_BYTES),
            cwd=workflow.worktree_path,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            return None
        return result.stdout

    async def _path_exists(self, workspace: Workspace, cwd: str, rel_path: str) -> bool:
        result = await self.runtime.exec(
            workspace,
            f"test -e {shlex.quote(rel_path)}",
            cwd=cwd,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        return result.exit_code == 0

    async def _constitution_ratified(self, workspace: Workspace) -> bool:
        """True only when constitution.md exists AND its placeholder tokens are filled in.

        ``specify init`` always scaffolds a placeholder ``.specify/memory/constitution.md``, so a
        plain existence check is meaningless; we treat the constitution as established only once
        ``/speckit.constitution`` has replaced the bracketed template tokens.
        """
        content = await self._read_file(
            workspace, workspace.workspace_path, PHASE_PLANS["constitution"].artifact
        )
        if not content or not content.strip():
            return False
        return CONSTITUTION_PLACEHOLDER.search(content) is None

    async def _list_dir(self, workspace: Workspace, cwd: str, rel_dir: str) -> list[str]:
        result = await self.runtime.exec(
            workspace,
            f"ls -1 {shlex.quote(rel_dir)}",
            cwd=cwd,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.exit_code != 0:
            return []
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    async def _read_open_questions(
        self, workspace: Workspace, workflow: SpecWorkflow
    ) -> list[dict]:
        working_dir = self._working_dir(workspace, workflow, "analyze")
        raw = await self._read_file(
            workspace, working_dir, f"{workflow.spec_dir}/open-questions.json"
        )
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    @staticmethod
    def _validate_spec_path(workflow: SpecWorkflow, rel_path: str) -> str:
        """Constrain an artifact request to files inside the workflow's spec directory."""
        candidate = rel_path.strip()
        prefix = workflow.spec_dir.rstrip("/") + "/"
        if (
            not candidate
            or candidate.startswith("/")
            or ".." in candidate.split("/")
            or not candidate.startswith(prefix)
        ):
            raise InvalidArtifactPathError(rel_path)
        return candidate

    async def _assert_prerequisites(self, workflow_id: UUID, phase_name: str) -> None:
        required = PREREQUISITES.get(phase_name, ())
        if not required:
            return
        result = await self.session.execute(
            select(SpecPhase.phase, SpecPhase.status).where(
                SpecPhase.workflow_id == workflow_id,
                SpecPhase.phase.in_(required),
            )
        )
        statuses = {phase: status for phase, status in result.all()}
        missing = [name for name in required if statuses.get(name) != "approved"]
        if missing:
            raise SpecGateError(
                f"Phase '{phase_name}' requires approved: {', '.join(missing)}"
            )
        if phase_name == "implement":
            # Plan 12 C4b: with the workspace option on, also QA probes a person approved.
            workflow = await self.session.get(SpecWorkflow, workflow_id)
            workspace = await self.session.get(Workspace, workflow.workspace_id)
            implement = await self._load_phase(self.session, workflow_id, "implement")
            if blocker := spec_qa.gate_blocker(workspace, workflow, implement):
                raise SpecGateError(blocker)

    async def _get_workspace(self, workspace_id: UUID, user_id: UUID) -> Workspace:
        workspace = await self.session.get(Workspace, workspace_id)
        if workspace is None or workspace.owner_id != user_id:
            raise WorkspaceNotFoundError
        return workspace

    async def _get_workflow_row(self, workspace_id: UUID, workflow_id: UUID) -> SpecWorkflow:
        workflow = await self.session.get(SpecWorkflow, workflow_id)
        if workflow is None or workflow.workspace_id != workspace_id:
            raise SpecWorkflowNotFoundError
        return workflow

    async def _get_phase_row(
        self, workflow_id: UUID, phase_name: str, *, for_update: bool = False
    ) -> SpecPhase:
        if phase_name not in PHASE_PLANS:
            raise InvalidSpecPhaseError(phase_name)
        if for_update:
            phase = await self.session.scalar(
                select(SpecPhase)
                .where(SpecPhase.workflow_id == workflow_id, SpecPhase.phase == phase_name)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        else:
            phase = await self._load_phase(self.session, workflow_id, phase_name)
        if phase is None:
            raise SpecPhaseNotFoundError(phase_name)
        return phase

    @staticmethod
    async def _load_phase(
        session: AsyncSession, workflow_id: UUID, phase_name: str
    ) -> SpecPhase | None:
        result = await session.execute(
            select(SpecPhase).where(
                SpecPhase.workflow_id == workflow_id,
                SpecPhase.phase == phase_name,
            )
        )
        return result.scalar_one_or_none()

    async def verify_implement(
        self, workspace_id: UUID, workflow_id: UUID, user_id: UUID
    ) -> VerificationRun:
        """(Re)start the linked verification run for ``implement`` awaiting review."""
        lifecycle.ensure_accepting_work()
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        phase = await self._get_phase_row(workflow_id, "implement")
        if phase.status != "awaiting_review":
            raise SpecPhaseNotReviewableError("implement")
        criteria = await criteria_for_workflow(self.session, workspace, workflow)
        if criteria is None:
            raise SpecVerificationNotConfiguredError
        return await start_spec_verification(
            settings=self.settings,
            session_maker=self.session_maker,
            workflow=workflow,
            user_id=user_id,
            criteria=criteria,
            runtime=self.runtime,
        )

    async def open_pull_request(
        self,
        workspace_id: UUID,
        workflow_id: UUID,
        user_id: UUID,
        *,
        github_client: GitHubClient | None = None,
    ) -> tuple[PullRequest, bool]:
        """Hand a completed workflow over as a GitHub PR; ``(pr, created)``.

        The verified tree is the worktree's *working tree* (verification fixes are never
        committed), so it is committed before the branch is pushed. Idempotent: a linked
        workflow returns its PR, and a PR already open for the branch is adopted.
        """
        lifecycle.ensure_accepting_work()
        workspace = await self._get_workspace(workspace_id, user_id)
        workflow = await self._get_workflow_row(workspace_id, workflow_id)
        if workflow.pull_request_id is not None:
            linked = await self.session.get(PullRequest, workflow.pull_request_id)
            if linked is not None:
                return linked, False
        if workflow.status != "completed" or not workflow.worktree_path:
            raise SpecWorkflowNotReadyForPullRequestError

        cipher = WorkspaceSecretCipher(self.settings.workspace_env_encryption_key)
        pull_requests = PullRequestService(
            self.session, cipher, self.settings, client=github_client
        )
        # Fail before pushing anything when this workspace cannot open PRs.
        await pull_requests.ensure_supported(workspace_id, user_id)

        repo = RepositoryService(self.session, cipher, self.runtime)
        name, email = await self._commit_identity(self.session, workflow.user_id)
        try:
            await repo.commit(
                workspace_id,
                user_id,
                f"spec({workflow.feature_slug}): verification fixes",
                worktree_path=workflow.worktree_path,
                author_name=name,
                author_email=email,
            )
        except NoChangesToCommitError:
            pass
        await repo.push(workspace_id, user_id, worktree_path=workflow.worktree_path)

        body = build_pr_body(
            workflow,
            repo_url=workspace.repo_url or "",
            spec_excerpt=await self._read_spec_excerpt(workspace, workflow),
            run=await self.session.scalar(
                select(VerificationRun)
                .options(selectinload(VerificationRun.evidence))
                .where(
                    VerificationRun.spec_workflow_id == workflow.id,
                    VerificationRun.status == "approved",
                )
                .order_by(VerificationRun.updated_at.desc())
                .limit(1)
            ),
            approved_at=(await self._get_phase_row(workflow.id, "implement")).reviewed_at,
            scaffold_files=await self._count_scaffold_files(workspace, workflow),
            has_decision_log=await self._path_exists(
                workspace,
                self._working_dir(workspace, workflow, "implement"),
                f"{workflow.spec_dir.strip('/')}/{decision_log.LOG_NAME}",
            ),
        )
        try:
            pr = await pull_requests.create(
                workspace_id,
                user_id,
                head=workflow.branch,
                base=None,
                title=workflow.feature_name,
                body=body,
                draft=False,
            )
        except GitHubApiError as error:
            # A retry after a lost response, or a PR opened by hand: adopt it.
            if error.status_code != 422 or "already exists" not in error.message.lower():
                raise
            pr = await pull_requests.find_open(workspace_id, user_id, workflow.branch)
            if pr is None:
                raise

        workflow.pull_request_id = pr.id
        await self.session.commit()
        try:
            await AuditLogService(self.session).record(
                user_id=user_id,
                workspace_id=workspace_id,
                action="spec_pull_request_opened",
                target_type="spec_workflow",
                target_id=workflow.id,
                metadata={"number": pr.number, "url": pr.url, "head": pr.head},
            )
            await NotificationService(self.session).create(
                user_id=user_id,
                workspace_id=workspace_id,
                notification_type="pull_request_opened",
                title="Pull request opened",
                message=f"'{workflow.feature_name}' was opened as PR #{pr.number}.",
            )
        except Exception:
            logger.exception("spec_pull_request_record_failed", workflow_id=str(workflow.id))
        return pr, True

    async def _start_implement_verification(
        self,
        session: AsyncSession,
        workflow: SpecWorkflow,
        phase: SpecPhase,
        user_id: UUID,
        criteria: PlanCriteria,
    ) -> None:
        """Start the linked verification run; a refusal still leaves implement for review."""
        try:
            await start_spec_verification(
                settings=self.settings,
                session_maker=self.session_maker,
                workflow=workflow,
                user_id=user_id,
                criteria=criteria,
                runtime=self.runtime,
            )
        except Exception as error:
            # Never silent: implement is already parked for review, so tell the human why
            # nothing is verifying it (they can re-run verification).
            if isinstance(error, VerificationRunAlreadyActiveError):
                reason = "another verification run is active in this workspace"
            else:
                logger.exception(
                    "spec_verification_start_failed", workflow_id=str(workflow.id)
                )
                reason = "it could not be started"
            await self._notify_and_audit(
                session,
                workspace_id=workflow.workspace_id,
                user_id=user_id,
                action="spec_verification_not_started",
                phase=phase,
                notification_type="spec_verification_not_started",
                title="Verification not started",
                message=f"The implement phase was not verified: {reason}. Re-run verification.",
            )
            return
        await self._notify_and_audit(
            session,
            workspace_id=workflow.workspace_id,
            user_id=user_id,
            action="spec_verification_started",
            phase=phase,
            notification_type="spec_phase_awaiting_review",
            title="Implement is being verified",
            message="The implement phase finished; its tests are running before review.",
        )

    @staticmethod
    async def _notify_and_audit(
        session: AsyncSession,
        *,
        workspace_id: UUID,
        user_id: UUID,
        action: str,
        phase: SpecPhase,
        notification_type: str,
        title: str,
        message: str,
    ) -> None:
        await AuditLogService(session).record(
            user_id=user_id,
            workspace_id=workspace_id,
            action=action,
            target_type="spec_phase",
            target_id=phase.id,
            metadata={"phase": phase.phase, "workflow_id": phase.workflow_id},
        )
        await NotificationService(session).create(
            user_id=user_id,
            workspace_id=workspace_id,
            notification_type=notification_type,
            title=title,
            message=message,
        )
