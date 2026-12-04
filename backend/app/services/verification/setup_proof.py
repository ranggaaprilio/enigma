"""Setup proof and the environment gate (Plan 11 B5).

Setup is done when Enigma itself has executed the proposed contract, not when the agent says
so. When a ``role="devops"`` agent run completes, ``start_setup_verification`` creates a
``kind="setup"`` verification run naming it (``setup_agent_run_id``). The orchestrator drives
it through ``testing`` one ``SetupProver.step`` at a time, then parks it at the gate:

1. **Clean slate:** the setup agent probably left its own processes running (Postgres, the app).
   On each port a proposed *service* declares, the workspace's active Enigma services are
   stopped -- including its own dev service if it runs there -- and then every process still
   listening on those ports is killed, so the proof can neither conflict nor pass on a leftover
   process. Nothing on any other port is touched.
2. The run's proposals, by id: ``install`` -> support services (``role="custom"``, started and
   each waited for on its port, so a database is up before migrations) -> ``migrate`` ->
   ``seed`` -> the app (``role="dev"``, started and waited for) -> ``test``, executed once.

**The proof runs without the workspace's secrets:** commands and services get only the
non-secret ``ENIGMA_*`` exports, never a decrypted workspace env value (those are read only to
mask output). After approval the enabled commands run with the workspace env as usual.

Each step writes one evidence row (``detail.command_id``), so a resumed proof skips what is done.
No database session is held while the sandbox works. A failed ``install``/``migrate``/``seed``
or a service that never listens ends the proof at the gate; a failing test is recorded but does
not fail setup (setup proves the suite can run). Only a complete, passing proof may be approved
(``setup_approval_blocker``), by the workspace owner. Approving enables the proposals
(``enable_setup_proposals``, in the approval's own transaction) and then relaunches the app as
the primary service (``promote_setup_app``); rejecting, stopping or superseding a proof stops
its services and drops their rows while the proposals stay disabled.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.session import async_session_maker
from app.models import (
    AgentRun,
    CustomCommand,
    VerificationEvidence,
    VerificationRun,
    Workspace,
    WorkspaceService,
)
from app.services import agent_requests
from app.services.agent_roles import agent_role
from app.services.audit import AuditLogService
from app.services.command_ports import infer_port
from app.services.env_templates import enigma_exports, substitute
from app.services.git_providers import redact_secrets
from app.services.run_paths import join_subpath, validate_relative_subpath
from app.services.sandbox import (
    CommandTimeoutError,
    SandboxRuntime,
    SandboxRuntimeError,
    get_sandbox_runtime,
)
from app.services.sandbox_probe import probe_ports
from app.services.service_scripts import free_ports_command
from app.services.verification.execution import build_orchestrator, start_verification_run
from app.services.verification.orchestrator import (
    ACTIVE_STATUSES,
    VerificationRunAlreadyActiveError,
)
from app.services.verification.test_runner import _output_tail
from app.services.workspace_env import build_template_context, redactable_env_values
from app.services.workspace_env import resolve as resolve_env
from app.services.workspace_services import WorkspaceServiceManager

logger = structlog.get_logger(__name__)

NO_PROPOSALS = "the setup run proposed no commands"
PLAN_REF_MAX_CHARS = 4_000
_POLL_SECONDS = 1.0
_TASK_ROLES = ("install", "migrate", "seed")


def order_proposals(proposals: list[CustomCommand]) -> list[CustomCommand]:
    """install -> support services -> migrate -> seed -> the app -> test (Plan 11 B5)."""

    def rank(command: CustomCommand) -> int:
        if command.role == "install":
            return 0
        if command.role == "custom":
            return 1
        if command.role == "migrate":
            return 2
        if command.role == "seed":
            return 3
        if command.role == "dev":
            return 4
        return 5  # test

    return sorted(proposals, key=lambda c: (rank(c), c.sort_order, c.created_at, str(c.id)))


def _is_service(command: CustomCommand) -> bool:
    return command.role in ("custom", "dev")


def _service_port(command: CustomCommand) -> int | None:
    return command.port or infer_port(command.command)


class SetupProver:
    """Executes one step of a setup proof per call (``SetupStepper`` for the orchestrator)."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_maker: async_sessionmaker[AsyncSession] | None = None,
        runtime: SandboxRuntime | None = None,
        manager_factory: Callable[[AsyncSession], WorkspaceServiceManager] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.session_maker = session_maker or async_session_maker
        self.runtime = runtime or get_sandbox_runtime()
        self.manager_factory = manager_factory or (
            lambda session: WorkspaceServiceManager(session, settings, self.runtime)
        )
        self.sleep = sleep
        self.clock = clock

    async def step(self, workspace: Workspace, run: VerificationRun) -> bool:
        """Do the next undone step; ``True`` when the proof is over (go to the gate).

        Everything the step needs is read in one short session, which is closed before the
        sandbox runs anything; the evidence is written in another short session.
        """
        async with self.session_maker() as session:
            owned = await session.get(Workspace, workspace.id)
            proposals = await _proposals(session, run.setup_agent_run_id)
            evidence = list(
                await session.scalars(
                    select(VerificationEvidence).where(VerificationEvidence.run_id == run.id)
                )
            )
            if not proposals:
                if not evidence:
                    detail = {"step": "proposals", "error": NO_PROPOSALS}
                    session.add(_evidence(run, "failed", detail))
                    await session.commit()
                return True
            actor_id = run.created_by or owned.owner_id
            cleaned = any(e.detail.get("step") == "clean_slate" for e in evidence)
            done = {e.detail.get("command_id") for e in evidence}
            pending = next((p for p in proposals if str(p.id) not in done), None)
            if cleaned and pending is None:
                return True
            env, secrets, env_error = await self._command_env(session, owned)

        if not cleaned:
            await self._clean_slate(owned, run, proposals, actor_id, secrets)
            return False
        if pending.role == "test":
            await self._run_command(owned, run, pending, env, secrets, env_error, kind="test")
            return False
        if _is_service(pending):
            record = await self._start_service(owned, run, pending, actor_id, secrets)
        else:
            record = await self._run_command(
                owned, run, pending, env, secrets, env_error, kind="setup"
            )
        # A failed install/migrate/seed, or a service that never listens, ends the proof.
        return record.status != "passed"

    async def _clean_slate(
        self,
        workspace: Workspace,
        run: VerificationRun,
        proposals: list[CustomCommand],
        actor_id: UUID,
        secrets: tuple[str, ...],
    ) -> None:
        ports = sorted(
            {port for p in proposals if _is_service(p) and (port := _service_port(p)) is not None}
        )
        detail: dict = {
            "step": "clean_slate",
            "ports": ports,
            "stopped_services": [],
            "killed_pids": [],
        }
        status = "passed"
        if ports:
            try:
                # The manager owns its session (it stops services through the sandbox itself).
                async with self.session_maker() as session:
                    owned = await session.get(Workspace, workspace.id)
                    detail["stopped_services"] = await self.manager_factory(
                        session
                    ).stop_on_ports(owned, set(ports), actor_id)
            except Exception as error:  # best-effort: the listen-table pass still runs
                logger.warning("setup_clean_slate_services_failed", error_type=type(error).__name__)
            command = free_ports_command(ports)
            try:
                result = await self.runtime.exec(
                    workspace, command, cwd=workspace.workspace_path, timeout=30
                )
                detail["killed_pids"] = json.loads(result.stdout.strip() or "{}").get("killed", [])
            except (SandboxRuntimeError, ValueError) as error:
                status = "error"
                detail["error"] = redact_secrets(
                    f"could not clear the ports: {type(error).__name__}", *secrets
                )
        await self._write(_evidence(run, status, detail))

    async def _run_command(
        self,
        workspace: Workspace,
        run: VerificationRun,
        proposal: CustomCommand,
        env: dict[str, str],
        secrets: tuple[str, ...],
        env_error: str | None,
        *,
        kind: str,
    ) -> VerificationEvidence:
        detail = _proposal_detail(proposal)
        if env_error is not None:
            status = "error"
            detail["error"] = redact_secrets(env_error, *secrets)
        else:
            try:
                cwd = join_subpath(
                    workspace.workspace_path,
                    validate_relative_subpath(workspace.app_root),
                    validate_relative_subpath(proposal.cwd),
                )
                timeout = min(
                    proposal.timeout_seconds or self.settings.agent_setup_command_timeout_seconds,
                    self.settings.command_run_max_timeout_seconds,
                )
                result = await self.runtime.exec(
                    workspace,
                    f"/bin/sh -lc {shlex.quote(proposal.command)}",
                    cwd=cwd,
                    env=env or None,
                    timeout=timeout,
                )
            except (CommandTimeoutError, SandboxRuntimeError, ValueError, LookupError) as error:
                status = "error"
                detail["error"] = redact_secrets(str(error), *secrets)
            else:
                status = "passed" if result.exit_code == 0 else "failed"
                output, truncated = _output_tail(
                    redact_secrets(result.stdout or "", *secrets),
                    redact_secrets(result.stderr or "", *secrets),
                )
                detail.update(exit_code=result.exit_code, output=output, truncated=truncated)
        return await self._write(
            VerificationEvidence(run_id=run.id, kind=kind, status=status, detail=detail)
        )

    async def _start_service(
        self,
        workspace: Workspace,
        run: VerificationRun,
        proposal: CustomCommand,
        actor_id: UUID,
        secrets: tuple[str, ...],
    ) -> VerificationEvidence:
        detail = _proposal_detail(proposal)
        port = _service_port(proposal)
        detail["port"] = port
        status = "passed"
        if port is None:
            status, detail["error"] = "failed", "the service declares no port to wait on"
        else:
            try:
                # The manager owns its session for the launch; the port wait below holds none.
                async with self.session_maker() as session:
                    owned = await session.get(Workspace, workspace.id)
                    command = await session.get(CustomCommand, proposal.id)
                    manager = self.manager_factory(session)
                    await manager.start_for_proposal(owned, command, actor_id)
            except Exception as error:
                # Limit, port conflict, not cloned, a launch failure: evidence, never a crash.
                status = "failed"
                detail["error"] = redact_secrets(str(error) or type(error).__name__, *secrets)
            else:
                if not await self._wait_for_port(workspace, port):
                    timeout = self.settings.verification_app_start_timeout_seconds
                    status = "failed"
                    detail["error"] = f"port {port} did not start listening within {timeout} s"
        return await self._write(
            VerificationEvidence(run_id=run.id, kind="setup", status=status, detail=detail)
        )

    async def _write(self, record: VerificationEvidence) -> VerificationEvidence:
        async with self.session_maker() as session:
            session.add(record)
            await session.commit()
        return record

    async def _wait_for_port(self, workspace: Workspace, port: int) -> bool:
        deadline = self.clock() + self.settings.verification_app_start_timeout_seconds
        while True:
            if port in await probe_ports(self.runtime, workspace, [port]):
                return True
            remaining = deadline - self.clock()
            if remaining <= 0:
                return False
            await self.sleep(min(_POLL_SECONDS, remaining))

    async def _command_env(
        self, session: AsyncSession, workspace: Workspace
    ) -> tuple[dict[str, str], tuple[str, ...], str | None]:
        """``(env, secrets, error)`` for a proof step.

        ``env`` is the non-secret ``ENIGMA_*`` exports only. The workspace's stored values are
        decrypted solely to mask them (``secrets``) in output and errors, never handed to the
        sandbox. ``error`` is a reason the env could not be built (the step records it).
        """
        secrets: tuple[str, ...] = ()
        try:
            stored = await resolve_env(session, self.settings, workspace.id)
            context = await build_template_context(
                session,
                self.settings,
                workspace,
                branch=workspace.default_branch,
                self_service_id=None,
            )
            exports = enigma_exports(context)
            secrets = redactable_env_values(stored, exclude=set(exports.values()))
            env, _problems = substitute(dict(exports), context, strict=True)
        except Exception as error:
            return {}, secrets, str(error) or type(error).__name__
        return env, secrets, None


def _proposal_detail(proposal: CustomCommand) -> dict:
    return {
        "step": proposal.role,
        "name": proposal.name,
        "command_id": str(proposal.id),
        "command": proposal.command,
    }


def _evidence(run: VerificationRun, status: str, detail: dict) -> VerificationEvidence:
    return VerificationEvidence(run_id=run.id, kind="setup", status=status, detail=detail)


async def _proposals(session: AsyncSession, agent_run_id: UUID | None) -> list[CustomCommand]:
    if agent_run_id is None:
        return []
    rows = await session.scalars(
        select(CustomCommand).where(CustomCommand.proposed_by_agent_run_id == agent_run_id)
    )
    return order_proposals(list(rows))


# --- start, gate ------------------------------------------------------------------------------


async def start_setup_verification(
    session_maker: async_sessionmaker[AsyncSession], settings: Settings, agent_run_id: UUID
) -> UUID | None:
    """Start the proof of a just-completed setup (``role="devops"``) run (Plan 11 B5).

    Never through ``auto_verify_agent_run`` (no workspace flag, no test-command criteria).
    ``None`` when nothing was started: the run did not complete, is not a setup run, or the
    workspace is busy verifying something else. If anything fails after the run is created, it
    is ended as ``error`` (so it never holds the workspace in ``planning``) and re-raised; the
    caller treats any exception as non-fatal to the agent run.
    """
    async with session_maker() as session:
        run = await session.get(AgentRun, agent_run_id)
        if (
            run is None
            or run.status != "completed"
            or not agent_role(run.role or "developer").registers_commands
        ):
            return None
        workspace_id, user_id = run.workspace_id, run.user_id
        plan_ref = f"Setup: {run.prompt.strip()}"[:PLAN_REF_MAX_CHARS]

    orchestrator = build_orchestrator(settings, session_maker=session_maker)
    try:
        verification = await orchestrator.create_run(
            workspace_id,
            plan_ref,
            created_by=user_id,
            kind="setup",
            setup_agent_run_id=agent_run_id,
        )
    except VerificationRunAlreadyActiveError:
        logger.info("setup_proof_skipped", agent_run_id=str(agent_run_id), reason="workspace_busy")
        return None
    try:
        async with session_maker() as session:
            # A newer setup proof supersedes an older one still waiting at the gate -- among
            # the proofs of runs a person started. A proof of a run started by an agent request
            # (Plan 12 C3) neither supersedes a person's pending gate nor is superseded by one.
            superseded = []
            if not await agent_requests.is_handler_run(session, agent_run_id):
                superseded = list(
                    await session.scalars(
                        update(VerificationRun)
                        .where(
                            VerificationRun.workspace_id == workspace_id,
                            VerificationRun.kind == "setup",
                            VerificationRun.status == "review",
                            VerificationRun.id != verification.id,
                            or_(
                                VerificationRun.setup_agent_run_id.is_(None),
                                VerificationRun.setup_agent_run_id.not_in(
                                    agent_requests.handler_run_ids()
                                ),
                            ),
                        )
                        .values(status="rejected")
                        .returning(VerificationRun.id)
                        .execution_options(synchronize_session=False)
                    )
                )
            await session.commit()
        for old_id in superseded:
            await stop_setup_services(session_maker, settings, old_id)
        await start_verification_run(verification.id, settings, session_maker=session_maker)
    except Exception:
        await orchestrator.end(verification.id, "error", ACTIVE_STATUSES)
        raise
    logger.info(
        "setup_proof_started",
        agent_run_id=str(agent_run_id),
        verification_run_id=str(verification.id),
    )
    return verification.id


async def setup_approval_blocker(session: AsyncSession, run: VerificationRun) -> str | None:
    """Why a setup proof may not be approved yet; ``None`` when it may (Plan 11 B5).

    Every ``install``/``migrate``/``seed`` step must have passed and every service must have
    listened. A failed ``test`` is allowed: setup proves the suite can run, not that it passes.
    A proof of nothing cannot be approved.
    """
    if run.kind != "setup":
        return None
    proposals = await _proposals(session, run.setup_agent_run_id)
    if not proposals:
        return f"There is nothing to approve: {NO_PROPOSALS}."
    evidence = await session.scalars(
        select(VerificationEvidence).where(
            VerificationEvidence.run_id == run.id, VerificationEvidence.kind == "setup"
        )
    )
    by_command = {e.detail.get("command_id"): e for e in evidence}
    for proposal in proposals:
        if proposal.role == "test":
            continue
        record = by_command.get(str(proposal.id))
        if record is None:
            return (
                f"The proof did not reach '{proposal.name}' ({proposal.role}); "
                "re-run setup before approving."
            )
        if record.status != "passed":
            return (
                f"'{proposal.name}' ({proposal.role}) did not pass in the proof; "
                "reject it or re-run setup."
            )
    return None


async def enable_setup_proposals(session: AsyncSession, run: VerificationRun) -> int:
    """Enable an approved setup proof's proposals; the number enabled. Does not commit.

    A proposal replaces an earlier **agent-proposed** command with the same role and name
    (disabled, never deleted). Commands with another name, and every command a person wrote
    (``proposed_by_agent_run_id`` NULL), are never touched.
    """
    if run.kind != "setup" or run.setup_agent_run_id is None:
        return 0
    proposals = list(
        await session.scalars(
            select(CustomCommand)
            .where(CustomCommand.proposed_by_agent_run_id == run.setup_agent_run_id)
            .with_for_update()
        )
    )
    for proposal in proposals:
        await session.execute(
            update(CustomCommand)
            .where(
                CustomCommand.workspace_id == proposal.workspace_id,
                CustomCommand.role == proposal.role,
                CustomCommand.name == proposal.name,
                CustomCommand.proposed_by_agent_run_id.is_not(None),
                CustomCommand.proposed_by_agent_run_id != run.setup_agent_run_id,
            )
            .values(enabled=False)
            .execution_options(synchronize_session=False)
        )
        proposal.enabled = True
        session.add(proposal)
    return len(proposals)


# --- a proof started by an agent request (Plan 12 C3) ------------------------------------------

# Proposals Enigma may enable without a person: support services only. "dev" and "test" mean
# "the app" and "the suite". "install", "migrate" and "seed" are narrower than the plan's
# "additive" on purpose (security review): the first enabled ``install`` command is spliced into
# every service launch, where it runs with the workspace's secrets, so an agent-written one is
# never enabled on an agent's request alone.
ADDITIVE_ROLES = ("custom",)
AUTO_APPROVED_ADDITIVE = "additive"


@dataclass(frozen=True)
class ProofOutcome:
    """How a request's setup proof ended: the request's status and the answer's text."""

    status: str  # fulfilled | refused | failed
    result: str


async def find_setup_proof(session: AsyncSession, agent_run_id: UUID) -> VerificationRun | None:
    return await session.scalar(
        select(VerificationRun)
        .where(
            VerificationRun.kind == "setup", VerificationRun.setup_agent_run_id == agent_run_id
        )
        .order_by(VerificationRun.created_at.desc())
        .limit(1)
    )


async def _is_additive(session: AsyncSession, proposals: list[CustomCommand]) -> bool:
    """Whether enabling ``proposals`` only adds to the environment: every one is a support
    service, none takes the role and name of an enabled command, and none sits on a port an
    enabled command or an existing service uses (it would answer in the app's place)."""
    if not proposals:
        return False
    own_ids = {proposal.id for proposal in proposals}
    enabled = [
        command
        for command in await session.scalars(
            select(CustomCommand).where(
                CustomCommand.workspace_id == proposals[0].workspace_id,
                CustomCommand.enabled.is_(True),
            )
        )
        if command.id not in own_ids
    ]
    taken_names = {(command.role, command.name) for command in enabled}
    taken_ports = {port for command in enabled if (port := _service_port(command))}
    # A service without a command (the built-in app service) keeps its port on its row.
    taken_ports |= {
        row.port
        for row in await session.scalars(
            select(WorkspaceService).where(
                WorkspaceService.workspace_id == proposals[0].workspace_id,
                WorkspaceService.port.is_not(None),
            )
        )
        if row.custom_command_id not in own_ids
    }
    seen_ports: set[int] = set()
    for proposal in proposals:
        port = _service_port(proposal)
        if (
            proposal.role not in ADDITIVE_ROLES
            or (proposal.role, proposal.name) in taken_names
            or port is None
            or port in taken_ports
            or port in seen_ports
        ):
            return False
        seen_ports.add(port)
    return True


async def _proof_summary(session: AsyncSession, run: VerificationRun) -> str:
    """What the proof showed, from Enigma's own evidence: one status line per proposal. Never
    the devops agent's account of what it did, and never command output: the answer is read by
    everyone who can open the workspace and goes into a model's prompt, while output stays on
    the proof's evidence."""
    evidence = await session.scalars(
        select(VerificationEvidence).where(
            VerificationEvidence.run_id == run.id, VerificationEvidence.kind == "setup"
        )
    )
    by_command = {e.detail.get("command_id"): e for e in evidence}
    lines: list[str] = []
    for proposal in await _proposals(session, run.setup_agent_run_id):
        record = by_command.get(str(proposal.id))
        status = record.status if record is not None else "not run"
        where = ""
        if _is_service(proposal) and _service_port(proposal):
            where = f" on 127.0.0.1:{_service_port(proposal)}"
        if _is_service(proposal) and status == "passed":
            status = "listening"
        lines.append(f"- {proposal.role} '{proposal.name}'{where}: {status}")
    return "\n".join(lines) or NO_PROPOSALS


async def settle_request_proof(
    session_maker: async_sessionmaker[AsyncSession],
    settings: Settings,
    proof_id: UUID,
    approver_id: UUID,
) -> ProofOutcome | None:
    """Apply the approval rule to the proof of a devops run an agent request started.

    ``None`` while there is nothing to settle yet: the proof is still running, or it waits at
    the gate for a person. A person decides whenever the proof is not plainly additive (a
    proposal is the app or the suite, or replaces an enabled command), whenever the request's
    author is not the workspace owner (only the owner may enable commands), and while a person's
    own setup proof still waits at the gate (the first environment gate stays a person's).
    """
    async with session_maker() as session:
        run = await session.get(VerificationRun, proof_id)
        if run is None:
            return ProofOutcome("failed", "The proof of the environment change is gone.")
        if run.status in ACTIVE_STATUSES:
            return None
        summary = await _proof_summary(session, run)
        if run.status == "approved":
            return ProofOutcome("fulfilled", f"Provided and enabled:\n{summary}")
        if run.status == "rejected":
            return ProofOutcome("refused", f"The environment change was rejected.\n{summary}")
        if run.status != "review":
            return ProofOutcome("failed", f"The proof of the environment change failed.\n{summary}")

        blocker = await setup_approval_blocker(session, run)
        proposals = await _proposals(session, run.setup_agent_run_id)
        workspace = await session.get(Workspace, run.workspace_id)
        owner_asked = workspace is not None and workspace.owner_id == approver_id
        person_waiting = await session.scalar(
            select(VerificationRun.id)
            .where(
                VerificationRun.workspace_id == run.workspace_id,
                VerificationRun.kind == "setup",
                VerificationRun.status == "review",
                VerificationRun.id != run.id,
                or_(
                    VerificationRun.setup_agent_run_id.is_(None),
                    VerificationRun.setup_agent_run_id.not_in(agent_requests.handler_run_ids()),
                ),
            )
            .limit(1)
        )
        additive = blocker is None and await _is_additive(session, proposals)

    if blocker is not None:
        # Nothing a person could approve: close the gate, stop what the proof started.
        await reject_setup_verification(session_maker, settings, proof_id)
        return ProofOutcome("refused", f"{blocker}\n{summary}")
    if not additive or not owner_asked or person_waiting is not None:
        return None

    from app.services.verification.spec_link import approve_verification_run

    approved = await approve_verification_run(
        session_maker, proof_id, approver_id, auto_approved_reason=AUTO_APPROVED_ADDITIVE
    )
    if approved:
        async with session_maker() as session:
            try:
                await AuditLogService(session).record(
                    user_id=approver_id,
                    workspace_id=run.workspace_id,
                    action="verification_run_auto_approved",
                    target_type="verification_run",
                    target_id=proof_id,
                    metadata={
                        # Recorded under the request's author (the owner), decided by Enigma.
                        "actor": "enigma",
                        "reason": AUTO_APPROVED_ADDITIVE,
                        "setup_agent_run_id": str(run.setup_agent_run_id),
                    },
                )
            except Exception:
                logger.exception("setup_proof_auto_approve_audit_failed", run_id=str(proof_id))
    # Approved here or by a person at the same moment: the next step reads the row.
    return None


async def promote_setup_app(
    session_maker: async_sessionmaker[AsyncSession],
    settings: Settings,
    run_id: UUID,
    actor_id: UUID,
    *,
    runtime: SandboxRuntime | None = None,
) -> None:
    """After an approval commits: relaunch the proof's app as the primary service.

    The proof started the ``dev`` proposal on its own (non-primary) paths; once enabled it *is*
    the primary, which uses the primary's paths, so it would be an unstoppable orphan. Stop it
    on the paths it was started with, then start it as the primary (``run_primary_for``).
    The caller logs a failure; it never fails the approval.
    """
    async with session_maker() as session:
        run = await session.get(VerificationRun, run_id)
        if run is None or run.kind != "setup":
            return
        workspace = await session.get(Workspace, run.workspace_id)
        apps = [
            p
            for p in await _proposals(session, run.setup_agent_run_id)
            if p.role == "dev" and p.enabled
        ]
        if workspace is None or not apps:
            return
        manager = WorkspaceServiceManager(session, settings, runtime or get_sandbox_runtime())
        for app in apps:
            await manager.stop_proposal_service(workspace, app.id, actor_id)
        await manager.run_primary_for(workspace, None, actor_id)


async def reject_setup_verification(
    session_maker: async_sessionmaker[AsyncSession], settings: Settings, run_id: UUID
) -> bool:
    """Reject a setup proof at the gate: proposals stay disabled, its services are stopped."""
    from app.services.verification.orchestrator import VerificationOrchestrator

    async with session_maker() as session:
        changed = await VerificationOrchestrator._transition(
            session, run_id, "rejected", ("review",)
        )
        await session.commit()
    if changed:
        await stop_setup_services(session_maker, settings, run_id)
    return changed


async def stop_setup_services(
    session_maker: async_sessionmaker[AsyncSession],
    settings: Settings,
    run_id: UUID,
    *,
    runtime: SandboxRuntime | None = None,
) -> None:
    """Best-effort: stop the services a setup proof started (rejected, stopped or superseded)
    and drop the service rows of its still-disabled proposals, so nothing lingers in the
    workspace's services list."""
    async with session_maker() as session:
        run = await session.get(VerificationRun, run_id)
        if run is None or run.kind != "setup":
            return
        workspace = await session.get(Workspace, run.workspace_id)
        if workspace is None:
            return
        manager = WorkspaceServiceManager(session, settings, runtime or get_sandbox_runtime())
        for proposal in await _proposals(session, run.setup_agent_run_id):
            # An enabled proposal is an approved command now (an approval racing this stop):
            # never stop or drop it here.
            if not _is_service(proposal) or proposal.enabled:
                continue
            try:
                await manager.stop_for_command(workspace, proposal.id)
            except Exception as error:
                logger.warning(
                    "setup_proof_stop_failed",
                    run_id=str(run_id),
                    error_type=type(error).__name__,
                )
            if not proposal.enabled:
                await session.execute(
                    delete(WorkspaceService).where(
                        WorkspaceService.workspace_id == workspace.id,
                        WorkspaceService.custom_command_id == proposal.id,
                    )
                )
        await session.commit()
