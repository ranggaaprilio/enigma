"""Start the app a verification run observes (Plan 11 B1).

Observe used to assume a human had started the dev server. Before observing, the orchestrator
now asks an ``AppRunner`` to make sure the workspace's primary service (its ``role="dev"``
command, else the built-in mise ``dev`` task) runs in the run's checkout and that the observed
port listens. The seam keeps the orchestrator testable without a sandbox, like ``Fixer``.

``ServiceAppRunner`` is the production runner:

- **Checkout:** the source agent run's worktree (Plan 9), else the Spec Kit feature worktree
  (looked up by path: ``git worktree add`` there writes no row, so an unregistered one starts
  nothing — the base clone holds other code), else the base clone.
- **Caller:** ``WorkspaceServiceManager.run_primary_for``, a system entry point with no owner
  check, audited as the run's creator (the owner when the run has none).
- **Wait:** the sandbox's listen table (``sandbox_probe.probe_ports``), never a process name,
  bounded by ``VERIFICATION_APP_START_TIMEOUT_SECONDS``.
- **Restart (Plan 11 B6):** a primary already running on the checkout is restarted when an
  agent run finished there after it started, so the evidence is about the code under review.
- **Side effect, kept on purpose:** like a human pressing *Run*, the start sets ``desired`` and
  ``dev_worktree_id`` and stops a primary running on another worktree. The service is left
  running on the verified checkout, so the reviewer's preview shows the code under review.

Nothing here raises for an expected failure: the outcome says what happened, and the reason is
written for the human (never a sandbox path or a raw provider error).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.session import async_session_maker
from app.models import AgentRun, SpecWorkflow, VerificationRun, Workspace, WorkspaceWorktree
from app.services.access import can_drive, resolve_workspace_role
from app.services.sandbox import SandboxRuntime, get_sandbox_runtime
from app.services.sandbox_probe import probe_ports
from app.services.workspace_services import (
    WorkspaceServiceLimitError,
    WorkspaceServiceManager,
    WorkspaceServiceNotClonedError,
    WorkspaceServicePortConflictError,
    WorkspaceServiceRuntimeError,
    WorkspaceServiceWorkspacePathError,
)
from app.services.worktrees import WorktreeNotFoundError

logger = structlog.get_logger(__name__)

# ``ready``: the port listens. ``not_started``: nothing was started (no dev service, or no
# checkout to start it in); observe as before. ``failed``: the start or the wait failed; the
# reason is the observation evidence.
Outcome = Literal["ready", "not_started", "failed"]

_POLL_SECONDS = 1.0
_NO_SERVICE = "no dev service is configured for this workspace"
_UNREGISTERED_WORKTREE = (
    "the dev service was not started: the feature worktree is not registered as a worktree"
)
_START_FAILED = "the dev service failed to start; see its log under Services"
_NO_ACTOR = "the dev service was not started: the run's creator can no longer drive this workspace"
_ACTIVE = ("running", "installing")


@dataclass(frozen=True)
class AppStart:
    outcome: Outcome
    reason: str | None = None
    # True when this call started the service or moved it to the run's checkout.
    started: bool = False
    # True when a primary running on another checkout was stopped to start this one.
    displaced: bool = False
    # True when a service already running on the checkout was restarted, because an agent
    # run changed the code there after it started (Plan 11 B6).
    restarted: bool = False


class AppRunner(Protocol):
    async def ensure_app(
        self, workspace: Workspace, run: VerificationRun, port: int
    ) -> AppStart: ...


class ServiceAppRunner:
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

    async def ensure_app(
        self, workspace: Workspace, run: VerificationRun, port: int
    ) -> AppStart:
        async with self.session_maker() as session:
            # The manager writes the workspace row, so it must belong to this session.
            owned = await session.get(Workspace, workspace.id)
            if owned is None:
                return AppStart("failed", "the workspace no longer exists")
            worktree_id, skip_reason = await _checkout_for(session, owned, run)
            if skip_reason is not None:
                return AppStart("not_started", skip_reason)
            actor_id = run.created_by or owned.owner_id
            # The creator passed services/access.py when the run was created; they may have
            # left the team or become a viewer since. Re-check before driving the service.
            role = await resolve_workspace_role(session, owned, actor_id)
            if role is None or not can_drive(role):
                return AppStart("not_started", _NO_ACTOR)
            manager = self.manager_factory(session)
            before = await manager.primary_service(owned)
            # ``primary_service`` returns the row the start mutates: copy what we compare.
            before_status, before_worktree = before.status, before.worktree_id
            before_started_at = getattr(before, "started_at", None)
            # A service that started before an agent run last changed this checkout (the run
            # under verification, or a fix) may still serve the old code: observing it would
            # be evidence about code nobody is reviewing. Edits made by hand are not seen.
            # The same goes for a copy of the app the agent left on the port while the
            # service itself is down. (A primary on another checkout is replaced anyway.)
            active = before_status in _ACTIVE
            restart = (not active or before_worktree == worktree_id) and await _changed_since(
                session, owned.id, worktree_id, before_started_at
            )
            try:
                row = await manager.run_primary_for(
                    owned, worktree_id, actor_id, restart=restart
                )
            except WorktreeNotFoundError:
                return AppStart("failed", "the run's worktree no longer exists")
            except WorkspaceServiceNotClonedError:
                return AppStart("failed", "the repository is not cloned yet")
            except WorkspaceServiceLimitError as error:
                # Its message is "Stop a service first (n/limit running)." -- two integers.
                return AppStart("failed", str(error))
            except (
                WorkspaceServiceRuntimeError,
                WorkspaceServicePortConflictError,
                WorkspaceServiceWorkspacePathError,
            ) as error:
                logger.warning(
                    "verification_app_start_failed",
                    run_id=str(run.id),
                    error_type=type(error).__name__,
                )
                return AppStart("failed", _START_FAILED)
            except Exception as error:
                # A failed start is evidence, never a failed run (spec section 6): anything else
                # escaping here would end the run as ``error`` with no observation at all.
                logger.exception(
                    "verification_app_start_crashed",
                    run_id=str(run.id),
                    error_type=type(error).__name__,
                )
                return AppStart("failed", _START_FAILED)
            status, last_error = row.status, row.last_error
            started = getattr(row, "started_at", None) != before_started_at or (
                before_status not in _ACTIVE and status in _ACTIVE
            )
            displaced = before_status in _ACTIVE and before_worktree != worktree_id
            restarted = restart and active

        if status == "error":
            if last_error == "no-config":
                return AppStart("not_started", _NO_SERVICE)
            return AppStart("failed", _START_FAILED, displaced=displaced, restarted=restarted)

        if await self._wait_for_port(workspace, port):
            return AppStart("ready", started=started, displaced=displaced, restarted=restarted)
        timeout = self.settings.verification_app_start_timeout_seconds
        return AppStart(
            "failed",
            f"port {port} did not start listening within {timeout} s",
            started=started,
            displaced=displaced,
            restarted=restarted,
        )

    async def _wait_for_port(self, workspace: Workspace, port: int) -> bool:
        deadline = self.clock() + self.settings.verification_app_start_timeout_seconds
        while True:
            if port in await probe_ports(self.runtime, workspace, [port]):
                return True
            remaining = deadline - self.clock()
            if remaining <= 0:
                return False
            await self.sleep(min(_POLL_SECONDS, remaining))


async def _changed_since(
    session: AsyncSession, workspace_id: UUID, worktree_id: UUID | None, since: datetime | None
) -> bool:
    """Whether an agent run finished in this checkout after ``since`` (``None`` = ever)."""
    if worktree_id is None:
        in_checkout = AgentRun.worktree_id.is_(None)
    else:
        in_checkout = AgentRun.worktree_id == worktree_id
    return (
        await session.scalar(
            select(AgentRun.id)
            .where(
                AgentRun.workspace_id == workspace_id,
                in_checkout,
                AgentRun.completed_at.is_not(None)
                if since is None
                else AgentRun.completed_at > since,
            )
            .limit(1)
        )
        is not None
    )


async def _checkout_for(
    session: AsyncSession, workspace: Workspace, run: VerificationRun
) -> tuple[UUID | None, str | None]:
    """``(worktree_id, skip_reason)``: where the run's code lives; ``None`` = the base clone."""
    if run.source_agent_run_id is not None:
        agent_run = await session.get(AgentRun, run.source_agent_run_id)
        return (agent_run.worktree_id if agent_run is not None else None), None
    if run.spec_workflow_id is not None:
        workflow = await session.get(SpecWorkflow, run.spec_workflow_id)
        if workflow is not None and workflow.worktree_path:
            worktree_id = await session.scalar(
                select(WorkspaceWorktree.id).where(
                    WorkspaceWorktree.workspace_id == workspace.id,
                    WorkspaceWorktree.path == workflow.worktree_path,
                )
            )
            if worktree_id is None:
                return None, _UNREGISTERED_WORKTREE
            return worktree_id, None
    return None, None
