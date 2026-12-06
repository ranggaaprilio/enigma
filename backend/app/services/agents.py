import asyncio
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.lifecycle import lifecycle
from app.core.metrics import (
    llm_request_seconds,
    llm_time_to_first_token_seconds,
    observe_llm_usage,
    observe_run_finished,
)
from app.core.middleware import current_request_id
from app.core.pricing import estimate_cost
from app.core.tracing import current_traceparent
from app.models import AgentEvent, AgentFileChange, AgentRun, AgentSession, SpecPhase, Workspace
from app.services import agent_requests, decision_log
from app.services.access import require_workspace_access
from app.services.agent_providers import AgentProvider, MockAgentProvider, OpenAIResponsesProvider
from app.services.agent_roles import agent_role
from app.services.agent_tools import WorkspaceToolError, WorkspaceTools
from app.services.audit import AuditLogService
from app.services.budgets import BudgetService
from app.services.capacity import ACTIVE_RUN_STATUSES, enforce_run_caps
from app.services.notifications import NotificationService
from app.services.repositories import RepositoryService
from app.services.runtime import (
    EventBus,
    InMemoryEventBus,
    InMemoryRunRegistry,
    RunLock,
    RunRegistry,
    event_bus,
    run_registry,
)
from app.services.runtime import run_lock as default_run_lock
from app.services.sandbox import get_sandbox_runtime
from app.services.workspaces import WorkspaceSecretCipher

logger = structlog.get_logger(__name__)

TERMINAL_RUN_STATUSES = ("completed", "error", "stopped")
# Partial unique index backing the one-active-run-per-workspace rule across replicas.
ONE_ACTIVE_RUN_INDEX = "uq_agent_runs_one_active_per_workspace"
SESSION_TITLE_MAX_CHARS = 80


class AgentRunAlreadyActiveError(Exception):
    pass


class AgentRunNotFoundError(Exception):
    pass


class AgentRunNotInWorkspaceError(Exception):
    pass


class AgentConfigurationError(Exception):
    pass


class AgentRoleRefusedError(Exception):
    """A run of this role cannot start: the role has no profile, only Enigma may start it, or
    this configuration cannot run it (HTTP 409)."""


class SetupRunRefusedError(AgentRoleRefusedError):
    """A setup (``role="devops"``) run cannot start under this configuration (HTTP 409)."""


class AgentSessionNotFoundError(Exception):
    pass


class AgentSessionArchivedError(Exception):
    pass


class AgentSessionReadOnlyError(Exception):
    """Plan 12 C8: the conversation belongs to a Spec Kit phase (HTTP 409). A person continues
    that work with *Request changes*, never with a turn of their own."""


def _without_nul(value: Any) -> Any:
    """``value`` with every NUL character removed from its strings, nested ones included."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {_without_nul(key): _without_nul(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_without_nul(item) for item in value]
    return value


class AgentRuntime:
    """Agent-run view over the process-local run state seam (see ``app.services.runtime``)."""

    def __init__(
        self, registry: RunRegistry | None = None, bus: EventBus | None = None
    ) -> None:
        self.registry = registry if registry is not None else InMemoryRunRegistry()
        self.bus = bus if bus is not None else InMemoryEventBus()

    @staticmethod
    def _topic(run_id: UUID) -> str:
        return f"agent_run:{run_id}"

    def register_run(self, run_id: UUID, task: asyncio.Task, stop_event: asyncio.Event) -> None:
        self.registry.register(run_id, task, stop_event)

    def forget_run(self, run_id: UUID) -> None:
        self.registry.forget(run_id)

    def register_provider(self, run_id: UUID, provider: AgentProvider) -> None:
        self.registry.register_provider(run_id, provider)

    def request_stop(self, run_id: UUID) -> None:
        self.registry.request_stop(run_id)

    def subscribe(self, run_id: UUID) -> asyncio.Queue[dict]:
        return self.bus.subscribe(self._topic(run_id))

    def unsubscribe(self, run_id: UUID, queue: asyncio.Queue[dict]) -> None:
        self.bus.unsubscribe(self._topic(run_id), queue)

    async def publish(self, run_id: UUID, payload: dict) -> None:
        await self.bus.publish(self._topic(run_id), payload)

    async def wait_ready(self, run_id: UUID) -> bool:
        return await self.bus.wait_ready(self._topic(run_id))


agent_runtime = AgentRuntime(run_registry, event_bus)


def event_payload(event: AgentEvent, request_id: str | None = None) -> dict:
    """A stream frame for ``event``; ``request_id`` is the run's (Epic 09), when it has one."""
    payload = {
        "id": str(event.id),
        "agent_run_id": str(event.agent_run_id),
        "event_type": event.event_type,
        "content": event.content,
        "tool_call_id": event.tool_call_id,
        "metadata": event.event_metadata,
        "created_at": event.created_at.isoformat(),
    }
    if request_id:
        payload["request_id"] = request_id
    return payload


def provider_from_settings(settings: Settings) -> AgentProvider:
    provider = settings.agent_provider.lower()
    if provider == "openhands":
        from app.services.openhands_provider import (
            OpenHandsAgentProvider,
            OpenHandsConfigurationError,
        )

        try:
            return OpenHandsAgentProvider(
                base_url=settings.openhands_llm_base_url,
                api_key=settings.openhands_llm_api_key,
                model=settings.openhands_llm_model,
                max_iterations=settings.openhands_max_iterations,
            )
        except OpenHandsConfigurationError as error:
            raise AgentConfigurationError(str(error)) from error
    if provider == "openai" or (provider == "auto" and settings.openai_api_key):
        if settings.openai_api_key:
            return OpenAIResponsesProvider(settings.openai_api_key, settings.openai_model)
    return MockAgentProvider()


async def provider_for_run(session: AsyncSession, settings: Settings) -> AgentProvider:
    """Resolve the agent provider for a run: the stored config wins, the environment is fallback.

    A ``platform_llm_settings`` row always drives the OpenHands provider -- it is the only
    provider that accepts a base URL (``OpenAIResponsesProvider`` hardcodes api.openai.com), so
    an OpenAI-*compatible* endpoint has to go through LiteLLM. With no row we defer entirely to
    ``provider_from_settings``, which stays sync and env-only so its existing unit tests and
    every env-configured deployment are untouched.

    With nothing configured at all the run is refused rather than answered by the mock provider,
    unless ``agent_allow_mock_provider`` opts in.
    """
    # Imported lazily: app.services.platform_llm imports app.models and app.services.workspaces,
    # and this module sits below both -- a module-level import risks a cycle. Matches the
    # existing lazy import of openhands_provider above.
    from app.services.openhands_provider import (
        OpenHandsAgentProvider,
        OpenHandsConfigurationError,
    )
    from app.services.platform_llm import (
        LlmSettingsDecryptionError,
        PlatformLlmSettingsService,
    )

    service = PlatformLlmSettingsService(
        session=session,
        cipher=WorkspaceSecretCipher(settings.workspace_env_encryption_key),
        settings=settings,
    )
    try:
        resolved = await service.resolve()
    except LlmSettingsDecryptionError as error:
        raise AgentConfigurationError(str(error)) from error

    if resolved is not None and resolved.source == "database":
        try:
            return OpenHandsAgentProvider(
                base_url=resolved.base_url,
                api_key=resolved.api_key,
                model=resolved.model,
                max_iterations=settings.openhands_max_iterations,
            )
        except OpenHandsConfigurationError as error:
            raise AgentConfigurationError(str(error)) from error

    provider = provider_from_settings(settings)
    if isinstance(provider, MockAgentProvider) and not settings.agent_allow_mock_provider:
        raise AgentConfigurationError(
            "No LLM is configured. A platform owner must set the LLM base URL and model in "
            "Settings before agent runs can start."
        )
    return provider


class AgentService:
    def __init__(
        self,
        session: AsyncSession,
        session_maker: async_sessionmaker[AsyncSession],
        settings: Settings,
        runtime: AgentRuntime = agent_runtime,
        run_lock: RunLock = default_run_lock,
    ) -> None:
        self.session = session
        self.session_maker = session_maker
        self.settings = settings
        self.runtime = runtime
        self.run_lock = run_lock

    async def _find_active_run_id(self, workspace_id: UUID) -> UUID | None:
        active = await self.session.execute(
            select(AgentRun.id).where(
                AgentRun.workspace_id == workspace_id,
                AgentRun.status.in_(ACTIVE_RUN_STATUSES),
            )
        )
        return active.scalar_one_or_none()

    async def create_run(
        self,
        workspace_id: UUID,
        user_id: UUID,
        prompt: str,
        working_dir: str | None = None,
        worktree_id: UUID | None = None,
        session_id: UUID | None = None,
        *,
        role: str = "developer",
        started_by_system: bool = False,
        allow_requests: bool = False,
    ) -> AgentRun:
        lifecycle.ensure_accepting_work()
        # Plan 12 C1: a role is what its profile says. No profile (an unknown name, or the
        # reserved ``architect`` before C7) and a system-only role asked for by a caller are
        # refused before anything is read, spent or written.
        try:
            run_role = agent_role(role)
        except ValueError as error:
            raise AgentRoleRefusedError(str(error)) from None
        if run_role.system_only and not started_by_system:
            raise AgentRoleRefusedError(
                f"A {run_role.name} run is started by Enigma, not on request."
            )
        workspace = await self._get_workspace(workspace_id, user_id, require_drive=True)
        # Plan 11 B3: the operator can turn setup runs off; an allowlist is the operator's closed
        # command set, which a setup run's raw shell commands would void. Both are refused
        # before anything is spent or written.
        if run_role.raw_shell and not self.settings.agent_setup_runs_enabled:
            raise SetupRunRefusedError(
                "Setup runs are turned off on this installation (AGENT_SETUP_RUNS_ENABLED=false)."
            )
        if run_role.raw_shell and self.settings.agent_command_allowlist_enabled:
            raise SetupRunRefusedError(
                "Setup runs need the command allowlist off (AGENT_COMMAND_ALLOWLIST_ENABLED): "
                "they run raw shell commands, which an allowlist cannot express."
            )
        # Block/warn before spending: an enforcing budget over its limit stops the run here.
        # Kept outside the locks: a budget warning notifies, and a notification commits, which
        # would release the advisory locks below before the run is inserted.
        await BudgetService(self.session).assert_within_budget(workspace, user_id)

        # Check-then-insert under the per-workspace lock so two concurrent requests cannot both
        # pass the "no active run" guard: the in-process lock serialises this replica, and a
        # transaction-scoped Postgres advisory lock (released at the commit below) serialises
        # replicas. It fails closed -- a lock error fails the request before anything is
        # inserted. The partial unique index stays the guarantee if the lock is ever bypassed.
        lock_key = f"agent_run:workspace:{workspace.id}"
        async with self.run_lock.hold(lock_key):
            await self.session.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
            )
            if await self._find_active_run_id(workspace.id) is not None:
                raise AgentRunAlreadyActiveError

            # Fair use (Epic 06): team/global concurrency caps.
            await enforce_run_caps(self.session, self.settings, workspace)

            provider = await provider_for_run(self.session, self.settings)
            # Plan 11 B4: only the OpenHands provider has the tools (register_command) a setup
            # run needs; mock and openai would run it without them.
            # Plan 12 C1: the same holds for every role that is useless without its tools.
            if run_role.requires_tools and provider.provider_name != "openhands":
                refusal = SetupRunRefusedError if run_role.raw_shell else AgentRoleRefusedError
                label = "Setup runs need" if run_role.raw_shell else f"A {run_role.name} run needs"
                raise refusal(
                    f"{label} the OpenHands provider (an OpenAI-compatible LLM "
                    "configured under Settings); this installation resolves "
                    f"'{provider.provider_name}'."
                )
            run = AgentRun(
                workspace_id=workspace.id,
                user_id=user_id,
                worktree_id=worktree_id,
                session_id=session_id,
                prompt=prompt,
                status="thinking",
                provider=provider.provider_name,
                model=provider.model_name,
                working_dir=working_dir,
                role=run_role.name,
                # Plan 12 C2: who may ask another role is decided here, by who starts the run
                # (a person's run may; a Spec Kit phase run and a fix run are linked to their
                # phase or verification only after this returns, so nothing later can tell).
                allow_requests=allow_requests,
                request_id=current_request_id(),
                traceparent=current_traceparent(),
            )
            try:
                # Savepoint: a violation rolls back only this insert, leaving the session usable.
                async with self.session.begin_nested():
                    self.session.add(run)
                    await self.session.flush()
            except IntegrityError as error:
                if ONE_ACTIVE_RUN_INDEX in str(error.orig):
                    raise AgentRunAlreadyActiveError from None
                raise

            if session_id is not None:
                agent_session = await self.session.get(AgentSession, session_id)
                if agent_session is not None:
                    # Auto-title from the first turn's prompt, and bump updated_at so the
                    # session sorts as recently active (onupdate only fires when a column
                    # actually changes).
                    if not agent_session.title:
                        agent_session.title = prompt[:SESSION_TITLE_MAX_CHARS]
                    agent_session.updated_at = datetime.now(UTC)
                    self.session.add(agent_session)

            await self.session.commit()
        await self.session.refresh(run)
        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace.id,
            action="agent_run_start",
            target_type="agent_run",
            target_id=run.id,
            metadata={"provider": run.provider, "model": run.model},
        )

        stop_event = asyncio.Event()
        task = asyncio.create_task(self._execute_run(run.id, stop_event, working_dir))
        self.runtime.register_run(run.id, task, stop_event)
        return run

    async def fail_active_run(
        self,
        run_id: UUID,
        reason: str,
        message: str,
    ) -> bool:
        """End a still-active run as ``error``/``reason``; a no-op if it already finished.

        The UPDATE is conditional on the run being active, so it never overwrites a terminal
        status written concurrently (e.g. a stop). Returns whether this call ended the run.
        """
        async with self.session_maker() as session:
            conditions = [AgentRun.id == run_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES)]
            result = await session.execute(
                update(AgentRun)
                .where(*conditions)
                .values(
                    status="error",
                    error_reason=reason,
                    error_message=message,
                    completed_at=datetime.now(UTC),
                )
                .returning(AgentRun.id)
            )
            if result.scalar_one_or_none() is None:
                return False  # nothing written; closing the session ends the transaction
            await session.flush()
            await self._persist_event(
                session, run_id, "error", message, {"status": "error", "reason": reason}
            )
            run = await session.get(AgentRun, run_id)
            await self._record_run_finished(session, run)
            await session.commit()
            return True

    # ------------------------------------------------------------------
    # Sessions (multi-turn conversations grouping runs)
    # ------------------------------------------------------------------

    async def _get_session(
        self,
        workspace_id: UUID,
        session_id: UUID,
        user_id: UUID,
        *,
        require_drive: bool = False,
    ) -> AgentSession:
        await self._get_workspace(workspace_id, user_id, require_drive=require_drive)
        result = await self.session.execute(
            select(AgentSession).where(
                AgentSession.id == session_id,
                AgentSession.workspace_id == workspace_id,
            )
        )
        agent_session = result.scalar_one_or_none()
        if agent_session is None:
            raise AgentSessionNotFoundError
        return agent_session

    async def create_session(
        self,
        workspace_id: UUID,
        user_id: UUID,
        title: str | None = None,
    ) -> AgentSession:
        workspace = await self._get_workspace(workspace_id, user_id, require_drive=True)
        agent_session = AgentSession(
            workspace_id=workspace.id,
            user_id=user_id,
            title=title,
            status="active",
        )
        self.session.add(agent_session)
        await self.session.flush()
        await self.session.commit()
        await self.session.refresh(agent_session)
        return agent_session

    async def list_sessions(
        self,
        workspace_id: UUID,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
    ) -> list[AgentSession]:
        await self._get_workspace(workspace_id, user_id)
        stmt = select(AgentSession).where(AgentSession.workspace_id == workspace_id)
        if status is not None:
            stmt = stmt.where(AgentSession.status == status)
        stmt = stmt.order_by(AgentSession.updated_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_session_detail(
        self,
        workspace_id: UUID,
        session_id: UUID,
        user_id: UUID,
    ) -> tuple[AgentSession, list[AgentRun]]:
        agent_session = await self._get_session(workspace_id, session_id, user_id)
        result = await self.session.execute(
            select(AgentRun)
            .where(AgentRun.session_id == agent_session.id)
            .order_by(AgentRun.started_at.asc(), AgentRun.id.asc())
        )
        return agent_session, list(result.scalars().all())

    async def update_session(
        self,
        workspace_id: UUID,
        session_id: UUID,
        user_id: UUID,
        title: str | None | object = ...,
        status: str | object = ...,
    ) -> AgentSession:
        agent_session = await self._get_session(
            workspace_id, session_id, user_id, require_drive=True
        )
        # Archiving would end the phase's conversation: only the phase's own stop does that.
        await self._refuse_phase_session(agent_session.id)
        if title is not ...:
            agent_session.title = title  # type: ignore[assignment]
        if status is not ...:
            agent_session.status = status  # type: ignore[assignment]
        agent_session.updated_at = datetime.now(UTC)
        self.session.add(agent_session)
        await self.session.flush()
        await self.session.commit()
        await self.session.refresh(agent_session)
        return agent_session

    async def delete_session(
        self,
        workspace_id: UUID,
        session_id: UUID,
        user_id: UUID,
    ) -> None:
        agent_session = await self._get_session(
            workspace_id, session_id, user_id, require_drive=True
        )
        # Deleting would end the phase's request and detach its runs and totals; the phase
        # is stopped by its owner (``POST /spec/.../phases/{phase}/stop``).
        await self._refuse_phase_session(agent_session.id)
        # Plan 12 C3: an open request of this conversation could never be answered, and it
        # would hold the workspace's one open slot.
        handler_ids = await agent_requests.end_session_requests(self.session, agent_session.id)
        # ON DELETE SET NULL detaches the runs; their history/events/file-changes survive.
        await self.session.delete(agent_session)
        await self.session.commit()
        for handler_id in handler_ids:
            # Nothing waits for a handler whose request just ended.
            await self.stop_active_run(handler_id)

    async def _refuse_phase_session(self, session_id: UUID) -> None:
        """Plan 12 C8: a Spec Kit phase's conversation is driven by the phase only."""
        if await self.session.scalar(
            select(SpecPhase.id).where(SpecPhase.session_id == session_id).limit(1)
        ):
            raise AgentSessionReadOnlyError

    async def append_turn(
        self,
        workspace_id: UUID,
        session_id: UUID,
        user_id: UUID,
        prompt: str,
        working_dir: str | None = None,
        worktree_id: UUID | None = None,
    ) -> AgentRun:
        # `_get_session` already enforces drive access on the workspace, and `create_run`
        # re-checks it, so no separate `_get_workspace` call is needed here.
        agent_session = await self._get_session(
            workspace_id, session_id, user_id, require_drive=True
        )
        if agent_session.status == "archived":
            raise AgentSessionArchivedError
        await self._refuse_phase_session(agent_session.id)
        return await self.create_run(
            workspace_id,
            user_id,
            prompt,
            working_dir=working_dir,
            worktree_id=worktree_id,
            session_id=session_id,
            # A person's turn in a conversation: an answer can come back to it (Plan 12 C2).
            allow_requests=True,
        )

    async def list_runs(
        self,
        workspace_id: UUID,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
        *,
        role: str | None = None,
    ) -> list[AgentRun]:
        workspace = await self._get_workspace(workspace_id, user_id)
        query = select(AgentRun).where(AgentRun.workspace_id == workspace.id)
        if role is not None:
            query = query.where(AgentRun.role == role)
        result = await self.session.execute(
            query.order_by(AgentRun.started_at.desc()).offset(offset).limit(limit)
        )
        return list(result.scalars().all())

    async def get_run(
        self,
        workspace_id: UUID,
        run_id: UUID,
        user_id: UUID,
        *,
        require_drive: bool = False,
    ) -> AgentRun:
        await self._get_workspace(workspace_id, user_id, require_drive=require_drive)
        result = await self.session.execute(
            select(AgentRun)
            .options(selectinload(AgentRun.events))
            .where(
                AgentRun.id == run_id,
                AgentRun.workspace_id == workspace_id,
            )
        )
        run = result.scalar_one_or_none()
        if run is None:
            raise AgentRunNotFoundError
        run.events.sort(key=lambda event: event.created_at)
        return run

    async def list_events(
        self,
        workspace_id: UUID,
        run_id: UUID,
        user_id: UUID,
        *,
        since: datetime | None = None,
    ) -> list[AgentEvent]:
        """The run's persisted events in stream order, optionally only those at or after
        ``since`` (inclusive: an event sharing the caller's high-water mark may be unsent)."""
        await self._get_workspace(workspace_id, user_id)
        run_exists = await self.session.scalar(
            select(AgentRun.id).where(
                AgentRun.id == run_id,
                AgentRun.workspace_id == workspace_id,
            )
        )
        if run_exists is None:
            raise AgentRunNotFoundError
        query = select(AgentEvent).where(AgentEvent.agent_run_id == run_id)
        if since is not None:
            query = query.where(AgentEvent.created_at >= since)
        result = await self.session.execute(query.order_by(AgentEvent.created_at, AgentEvent.id))
        return list(result.scalars().all())

    async def stop_run(self, workspace_id: UUID, run_id: UUID, user_id: UUID) -> AgentRun:
        """Stop an active run. Idempotent: stopping a run that already ended (or a second click)
        changes nothing and returns the run as it is."""
        run = await self.get_run(workspace_id, run_id, user_id, require_drive=True)
        await self.stop_active_run(run.id)
        await self.session.refresh(run)  # stopped now, or how it ended concurrently
        return run

    async def stop_active_run(self, run_id: UUID) -> bool:
        """Stop an active run on the system's behalf; ``True`` iff this call stopped it.

        No permission check: for runs the platform itself started and must end (a verification
        run's fix agent, whose author may since have lost access). Callers acting for a user
        go through ``stop_run``.
        """
        if not await self._transition(self.session, run_id, "stopped"):
            return False
        self.runtime.request_stop(run_id)
        await self._persist_event(self.session, run_id, "status", "stopped", {"status": "stopped"})
        run = await self.session.get(AgentRun, run_id, populate_existing=True)
        await self._record_run_finished(self.session, run)
        return True

    async def _transition(
        self, session: AsyncSession, run_id: UUID, status: str, **values
    ) -> bool:
        """Move an active run to ``status``; False, writing nothing, once it has already ended.

        The run state machine: ``thinking``/``executing`` move freely between each other and to
        a terminal status (``completed``/``error``/``stopped``), and a terminal status is final.
        Conditional on the row still being active, so concurrent actors -- a stop request, the
        startup sweep, the executing task -- cannot clobber each other, and a replayed
        transition is a no-op. In-memory ORM copies of the run are left stale; callers refresh
        what they read afterwards.
        """
        if status in TERMINAL_RUN_STATUSES:
            values.setdefault("completed_at", datetime.now(UTC))
        result = await session.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
            .values(status=status, **values)
            .returning(AgentRun.id)
            .execution_options(synchronize_session=False)
        )
        return result.scalar_one_or_none() is not None

    async def create_file_change(
        self,
        run_id: UUID,
        path: str,
        status: str,
        tool_call_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> AgentFileChange:
        session = session or self.session
        file_change = AgentFileChange(
            agent_run_id=run_id,
            path=path,
            status=status,
            tool_call_id=tool_call_id,
        )
        session.add(file_change)
        await session.flush()
        await session.commit()
        await session.refresh(file_change)
        return file_change

    async def get_file_changes_for_run(self, run_id: UUID) -> list[AgentFileChange]:
        result = await self.session.execute(
            select(AgentFileChange)
            .where(AgentFileChange.agent_run_id == run_id)
            .order_by(AgentFileChange.created_at.asc())
        )
        return list(result.scalars().all())

    async def get_file_changes_for_run_and_tool(
        self,
        run_id: UUID,
        tool_call_id: str,
    ) -> list[AgentFileChange]:
        result = await self.session.execute(
            select(AgentFileChange)
            .where(
                AgentFileChange.agent_run_id == run_id,
                AgentFileChange.tool_call_id == tool_call_id,
            )
            .order_by(AgentFileChange.created_at.asc())
        )
        return list(result.scalars().all())

    async def get_file_changes_for_run_capped(
        self,
        run_id: UUID,
        limit: int = 50,
    ) -> tuple[list[AgentFileChange], int, bool]:
        changes = await self.get_file_changes_for_run(run_id)
        total = len(changes)
        return changes[:limit], total, total > limit

    async def list_file_changes(
        self,
        workspace_id: UUID,
        run_id: UUID,
        user_id: UUID,
        limit: int = 50,
    ) -> tuple[list[AgentFileChange], int, bool]:
        workspace = await self._get_workspace(workspace_id, user_id)
        result = await self.session.execute(select(AgentRun).where(AgentRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            raise AgentRunNotFoundError
        if run.workspace_id != workspace.id:
            raise AgentRunNotInWorkspaceError
        return await self.get_file_changes_for_run_capped(run_id, limit)

    @staticmethod
    def _map_git_status_to_badge(status: str) -> str:
        status_lower = status.lower()
        if status_lower in ("added", "a", "untracked", "?"):
            return "created"
        if status_lower in ("modified", "m", "updated", "updated but unmerged", "u"):
            return "modified"
        if status_lower in ("deleted", "d", "removed"):
            return "deleted"
        if status_lower in ("renamed", "r", "copied", "c"):
            return "renamed"
        return "modified"

    async def _capture_baseline(
        self,
        workspace_id: UUID,
        session: AsyncSession | None = None,
        *,
        worktree_path: str | None = None,
    ) -> list:
        session = session or self.session
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            return []
        git_status = await self._read_git_status(session, workspace, worktree_path)
        if git_status is None or not git_status.cloned:
            return []
        return git_status.files

    async def _read_git_status(
        self,
        session: AsyncSession,
        workspace: Workspace,
        worktree_path: str | None,
    ):
        """Read git status for a run's working directory, or ``None`` if it cannot be read.

        Always reads as ``workspace.owner_id``: ``RepositoryService`` is owner-scoped, while a
        run's ``user_id`` may be any team member allowed to drive the workspace. Passing the
        run's user here made every non-owner run's status lookup raise, which the caller then
        swallowed — leaving the run with no recorded file changes at all.
        """
        cipher = WorkspaceSecretCipher(self.settings.workspace_env_encryption_key)
        runtime = get_sandbox_runtime()
        repo_service = RepositoryService(session, cipher, runtime)
        try:
            return await repo_service.status(
                workspace.id, workspace.owner_id, worktree_path=worktree_path
            )
        except Exception:
            return None

    async def _compute_file_changes(
        self,
        workspace_id: UUID,
        baseline: list,
        run_id: UUID,
        session: AsyncSession | None = None,
        *,
        worktree_path: str | None = None,
    ) -> list[AgentFileChange]:
        session = session or self.session
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            return []
        current_status = await self._read_git_status(session, workspace, worktree_path)
        if current_status is None or not current_status.cloned:
            return []
        baseline_dict = {f.path: f.status for f in baseline}
        changes: list[AgentFileChange] = []
        for file in current_status.files:
            if file.path not in baseline_dict or baseline_dict[file.path] != file.status:
                badge = self._map_git_status_to_badge(file.status)
                changes.append(
                    AgentFileChange(
                        agent_run_id=run_id,
                        path=file.path,
                        status=badge,
                        tool_call_id=None,
                    )
                )
        for change in changes:
            session.add(change)
        if changes:
            await session.flush()
            await session.commit()
        return changes

    async def _get_workspace(
        self,
        workspace_id: UUID,
        user_id: UUID,
        *,
        require_drive: bool = False,
    ) -> Workspace:
        workspace, _role = await require_workspace_access(
            self.session, workspace_id, user_id, require_drive=require_drive
        )
        return workspace

    async def _build_session_context(self, session: AsyncSession, run: AgentRun) -> str | None:
        """Assemble a transcript of prior turns in this run's session.

        Returns None for one-shot runs (no session) or a session's first turn, so those
        runs receive their raw prompt unchanged. Otherwise returns a chronological
        transcript of prior turns, keeping the most recent turns within a char budget.
        """
        if run.session_id is None:
            return None
        result = await session.execute(
            select(AgentRun)
            .where(AgentRun.session_id == run.session_id, AgentRun.id != run.id)
            .order_by(AgentRun.started_at.asc(), AgentRun.id.asc())
        )
        prior = list(result.scalars().all())
        if not prior:
            return None

        budget = self.settings.agent_session_context_char_budget
        blocks: list[str] = []
        used = 0
        # Walk newest-first so we keep the freshest turns when the budget is tight, then
        # reverse to restore chronological order for the transcript.
        for turn in reversed(prior):
            block = await self._format_turn_block(session, turn)
            if blocks and used + len(block) > budget:
                break
            blocks.append(block)
            used += len(block)
        blocks.reverse()
        return "\n\n".join(blocks)

    async def _format_turn_block(self, session: AsyncSession, turn: AgentRun) -> str:
        # output_text events are token-streamed fragments; concatenate in created_at order.
        text_result = await session.execute(
            select(AgentEvent.content)
            .where(
                AgentEvent.agent_run_id == turn.id,
                AgentEvent.event_type == "output_text",
            )
            .order_by(AgentEvent.created_at.asc())
        )
        assistant = "".join(text_result.scalars().all()).strip()
        cap = self.settings.agent_session_context_per_turn_char_cap
        if len(assistant) > cap:
            assistant = assistant[:cap] + "\n...[truncated]"

        files_result = await session.execute(
            select(AgentFileChange.path, AgentFileChange.status)
            .where(AgentFileChange.agent_run_id == turn.id)
            .order_by(AgentFileChange.created_at.asc())
        )
        files = list(files_result.all())

        parts = [f"User: {turn.prompt}"]
        if assistant:
            parts.append(f"Assistant: {assistant}")
        if turn.status == "error" and turn.error_message:
            parts.append(f"(Previous turn ended with error: {turn.error_message})")
        if files:
            summary = ", ".join(f"{path} ({status})" for path, status in files[:30])
            parts.append(f"Files changed: {summary}")
        return "\n".join(parts)

    async def _execute_run(
        self,
        run_id: UUID,
        stop_event: asyncio.Event,
        working_dir: str | None = None,
    ) -> None:
        async with self.session_maker() as session:
            try:
                run = await session.get(AgentRun, run_id)
                if run is None:
                    return
                workspace = await session.get(Workspace, run.workspace_id)
                if workspace is None:
                    return

                provider = await provider_for_run(session, self.settings)
                # The provider is resolved twice -- create_run stamps run.provider/run.model,
                # then this runs. Now that the config is editable at runtime, an owner saving
                # new settings in between would leave the run recording a model that never
                # ran, and estimate_cost keys off exactly these two columns. Re-stamp with
                # what will actually execute.
                if (run.provider, run.model) != (provider.provider_name, provider.model_name):
                    run.provider = provider.provider_name
                    run.model = provider.model_name
                    session.add(run)
                    await session.flush()
                self.runtime.register_provider(run.id, provider)
                terminal_event_received = False
                # Plan 11 B3: the policy comes from the row's role (services/agent_roles.py).
                run_role = agent_role(run.role or "developer")
                tools = WorkspaceTools(
                    workspace=workspace,
                    runtime=get_sandbox_runtime(),
                    command_timeout_seconds=run_role.command_timeout(self.settings),
                    max_command_output_chars=self.settings.agent_max_command_output_chars,
                    working_dir=working_dir,
                    allowlist_enabled=self.settings.agent_command_allowlist_enabled,
                    allowed_commands=frozenset(self.settings.agent_command_allowlist),
                    deny_dangerous=self.settings.agent_command_deny_dangerous,
                    setup_mode=run_role.raw_shell,
                    command_registrar=(
                        self._command_registrar(workspace.id, run.user_id, run.id)
                        if run_role.registers_commands
                        else None
                    ),
                    allowed_tools=frozenset(run_role.tools),
                    help_requester=(
                        self._help_requester(run.id) if agent_requests.may_ask(run) else None
                    ),
                    probe_proposer=(
                        self._probe_proposer(run.id) if run_role.proposes_probes else None
                    ),
                    finding_reporter=(
                        self._finding_reporter(run.id) if run_role.reports_findings else None
                    ),
                    decision_recorder=(
                        self._decision_recorder(run.id) if run_role.records_decisions else None
                    ),
                )

                # Read the baseline in the run's own working directory: a worktree-scoped run
                # edits ``worktrees/<slug>/``, so statting the base clone would both miss every
                # change the run makes and attribute pre-existing base-clone dirt to it.
                baseline = await self._capture_baseline(
                    workspace.id, session, worktree_path=working_dir
                )

                context = await self._build_session_context(session, run)
                prompt_for_provider = run.prompt
                if context:
                    prompt_for_provider = f"{context}\n\n---\nCurrent request:\nUser: {run.prompt}"
                if run_role.reads_decision_log:
                    # Plan 12 C7: a pointer, never the log's content; best effort, never stored.
                    pointer = await decision_log.decision_log_pointer(
                        session, get_sandbox_runtime(), workspace, working_dir
                    )
                    if pointer:
                        prompt_for_provider = f"{pointer}\n\n{prompt_for_provider}"
                if run_role.preamble:
                    # Prepended at execution, never stored: the row keeps the user's own words.
                    prompt_for_provider = f"{run_role.preamble}\n{prompt_for_provider}"

                llm_labels = {"provider": run.provider, "model": run.model or "unknown"}
                llm_started = time.perf_counter()
                first_event_at: datetime | None = None
                async for provider_event in provider.stream_response(
                    prompt_for_provider, tools, stop_event
                ):
                    # Every provider opens with a synthetic "thinking" status before any
                    # model call; the first *content* event is the first token.
                    if first_event_at is None and provider_event.event_type != "status":
                        first_event_at = datetime.now(UTC)
                        llm_time_to_first_token_seconds.labels(**llm_labels).observe(
                            time.perf_counter() - llm_started
                        )
                    if stop_event.is_set():
                        break
                    if provider_event.event_type == "status":
                        status_value = provider_event.metadata.get("status")
                        if status_value in ACTIVE_RUN_STATUSES + TERMINAL_RUN_STATUSES:
                            if not await self._transition(session, run.id, status_value):
                                # Ended elsewhere (stopped on another replica, reaped):
                                # that outcome stands, so stop the provider too.
                                stop_event.set()
                                break
                            if status_value in TERMINAL_RUN_STATUSES:
                                terminal_event_received = True
                    if (tokens_used := provider_event.metadata.get("tokens_used")) is not None:
                        run.tokens_used = int(tokens_used)
                        session.add(run)
                    if (input_tokens := provider_event.metadata.get("input_tokens")) is not None:
                        run.input_tokens = int(input_tokens)
                        session.add(run)
                    if (output_tokens := provider_event.metadata.get("output_tokens")) is not None:
                        run.output_tokens = int(output_tokens)
                        session.add(run)
                    await self._persist_event(
                        session,
                        run.id,
                        provider_event.event_type,
                        provider_event.content,
                        provider_event.metadata,
                    )

                llm_request_seconds.labels(**llm_labels).observe(
                    time.perf_counter() - llm_started
                )

                await session.refresh(run)
                if terminal_event_received:
                    await self._record_run_finished(
                        session, run, baseline, worktree_path=working_dir
                    )
                elif run.status in ACTIVE_RUN_STATUSES:
                    final_status = "stopped" if stop_event.is_set() else "completed"
                    if await self._transition(session, run.id, final_status):
                        await self._persist_event(
                            session,
                            run.id,
                            "status",
                            final_status,
                            {"status": final_status},
                        )
                        await session.refresh(run)
                        await self._record_run_finished(
                            session, run, baseline, worktree_path=working_dir
                        )
            except asyncio.CancelledError:
                if lifecycle.draining:
                    # Shutdown cancelled us: leave the row active for the reconciliation sweep
                    # to record why it ended.
                    raise
                await self._mark_stopped(run_id)
            except Exception as error:
                await self._mark_error(run_id, str(error))

    async def _persist_event(
        self,
        session: AsyncSession,
        run_id: UUID,
        event_type: str,
        content: str,
        metadata: dict,
    ) -> AgentEvent:
        # Postgres text and JSONB cannot hold NUL; a tool's output can (a binary file).
        content = _without_nul(content)
        metadata = _without_nul(metadata)
        raw_tool_call_id = metadata.get("tool_call_id")
        tool_call_id = str(raw_tool_call_id) if raw_tool_call_id is not None else None
        event = AgentEvent(
            agent_run_id=run_id,
            event_type=event_type,
            content=content,
            tool_call_id=tool_call_id,
            event_metadata=metadata,
        )
        session.add(event)
        await session.flush()
        await session.commit()
        await session.refresh(event)
        # The run is already in this session's identity map on the execution path, so this
        # is a lookup, not a query; the terminal paths pay one primary-key read.
        run = await session.get(AgentRun, run_id)
        await self.runtime.publish(
            run_id, event_payload(event, run.request_id if run is not None else None)
        )
        return event

    async def _mark_stopped(self, run_id: UUID) -> None:
        async with self.session_maker() as session:
            if not await self._transition(session, run_id, "stopped"):
                return
            await self._persist_event(session, run_id, "status", "stopped", {"status": "stopped"})
            run = await session.get(AgentRun, run_id)
            await self._record_run_finished(session, run)

    async def _mark_error(self, run_id: UUID, message: str) -> None:
        async with self.session_maker() as session:
            if not await self._transition(session, run_id, "error", error_message=message):
                return
            await self._persist_event(session, run_id, "error", message, {"status": "error"})
            run = await session.get(AgentRun, run_id)
            await self._record_run_finished(session, run)

    def _command_registrar(self, workspace_id: UUID, actor_id: UUID, run_id: UUID):
        """Plan 11 B4: the ``register_command`` callback a setup run's tools carry.

        Opens a fresh session per call -- never one held for the run's lifetime -- and goes
        through ``CommandService.propose_command_for`` (validation, audit). The run's creator
        is the audit actor. Returns the text the agent sees.
        """
        from app.services.commands import CommandProposalError, CommandService

        async def register(proposal) -> str:
            async with self.session_maker() as session:
                workspace = await session.get(Workspace, workspace_id)
                if workspace is None:
                    raise WorkspaceToolError("The workspace no longer exists")
                try:
                    row, created = await CommandService(
                        session, self.session_maker, self.settings
                    ).propose_command_for(workspace, actor_id, run_id, proposal)
                except CommandProposalError as error:
                    raise WorkspaceToolError(str(error)) from None
                except Exception:
                    # Never hand a database error's text (constraint names, SQL) to the model.
                    logger.exception("command_proposal_failed", agent_run_id=str(run_id))
                    raise WorkspaceToolError(
                        "The proposal could not be recorded; try again or report it in your "
                        "summary."
                    ) from None
            verb = "Proposed" if created else "Updated"
            return (
                f"{verb} {row.role} command '{row.name}'. It stays disabled until a person "
                "enables it."
            )

        return register

    def _help_requester(self, run_id: UUID):
        """Plan 12 C2: the ``request_help`` callback a run's tools carry. A fresh session per
        call, never one held for the run's lifetime. Returns the text the agent sees."""

        async def request(role: str, need: str) -> str:
            async with self.session_maker() as session:
                try:
                    await agent_requests.create_request(
                        session, self.settings, run_id=run_id, to_role=role, need=need
                    )
                except agent_requests.AgentRequestError as error:
                    raise WorkspaceToolError(str(error)) from None
                except Exception:
                    # Never hand a database error's text (constraint names, SQL) to the model.
                    logger.exception("agent_request_failed", agent_run_id=str(run_id))
                    raise WorkspaceToolError(
                        "The request could not be recorded; carry on without it and say what "
                        "is missing in your summary."
                    ) from None
            return (
                f"Request recorded for the {role} role. Your turn ends now; you will be "
                "continued with the answer."
            )

        return request

    def _probe_proposer(self, run_id: UUID):
        """Plan 12 C4a: the ``propose_probes`` callback a QA run's tools carry. A fresh session
        per call. Who may write, and where (the asker's conversation, or a Spec Kit workflow's
        gate in C4b), is decided from the rows by ``proposed_probes.record_for_run``."""
        from app.services.verification import proposed_probes

        async def propose(probes: tuple) -> str:
            async with self.session_maker() as session:
                try:
                    count, target = await proposed_probes.record_for_run(
                        session, run_id=run_id, probes=probes
                    )
                except proposed_probes.ProposedProbesError as error:
                    raise WorkspaceToolError(str(error)) from None
                except Exception:
                    # Never hand a database error's text (constraint names, SQL) to the model.
                    logger.exception("agent_probes_failed", agent_run_id=str(run_id))
                    raise WorkspaceToolError(
                        "The probes could not be recorded; report what you would have checked "
                        "in your summary."
                    ) from None
            if target == "workflow":
                # Plan 12 C4b: a Spec Kit workflow's gate; a person reviews the list first.
                return (
                    f"Recorded {count} probes. A person reviews them before the implementation "
                    "starts; you cannot change them. Finish with a short summary."
                )
            return (
                f"Recorded {count} probes. Enigma sends them to the running app when the work "
                "is verified; they cannot be changed. Finish with a short summary."
            )

        return propose

    def _finding_reporter(self, run_id: UUID):
        """Plan 12 C5: the ``report_finding`` callback a reviewer run's tools carry. A fresh
        session per call; who may write is decided from the rows by ``reviewer.record_finding``."""
        from app.services.verification import reviewer

        async def report(severity: str, file: str, line: int | None, summary: str) -> str:
            async with self.session_maker() as session:
                try:
                    count = await reviewer.record_finding(
                        session,
                        run_id=run_id,
                        severity=severity,
                        file=file,
                        line=line,
                        summary=summary,
                    )
                except reviewer.FindingError as error:
                    raise WorkspaceToolError(str(error)) from None
                except Exception:
                    # Never hand a database error's text (constraint names, SQL) to the model.
                    logger.exception("agent_finding_failed", agent_run_id=str(run_id))
                    raise WorkspaceToolError(
                        "The finding could not be recorded; describe it in your summary."
                    ) from None
            return f"Recorded finding {count} of at most {reviewer.MAX_FINDINGS}."

        return report

    def _decision_recorder(self, run_id: UUID):
        """Plan 12 C7: the ``record_decision`` callback an architect run's tools carry. A fresh
        session per call; who may record is decided from the rows by
        ``decision_log.record_decision``."""

        async def record(kind: str, title: str, decision: str, rationale: str) -> str:
            async with self.session_maker() as session:
                try:
                    return await decision_log.record_decision(
                        session,
                        run_id=run_id,
                        kind=kind,
                        title=title,
                        decision=decision,
                        rationale=rationale,
                        runtime=decision_log.get_sandbox_runtime(),
                    )
                except decision_log.DecisionError as error:
                    raise WorkspaceToolError(str(error)) from None
                except Exception:
                    # Never hand a database error's text (constraint names, SQL) to the model.
                    logger.exception("agent_decision_failed", agent_run_id=str(run_id))
                    raise WorkspaceToolError(
                        "The decision could not be recorded; give it in your summary."
                    ) from None

        return record

    async def _record_run_finished(
        self,
        session: AsyncSession,
        run: AgentRun,
        baseline: list | None = None,
        *,
        worktree_path: str | None = None,
    ) -> None:
        if baseline is not None:
            await self._compute_file_changes(
                run.workspace_id,
                baseline,
                run.id,
                session,
                worktree_path=worktree_path,
            )
        self._apply_estimated_cost(run)
        session.add(run)
        observe_run_finished(
            "agent", run.status, run.error_reason, run.started_at, run.completed_at
        )
        observe_llm_usage(
            run.provider,
            run.model,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=float(run.estimated_cost) if run.estimated_cost is not None else None,
        )
        notification_type = (
            "agent_run_completed" if run.status == "completed" else "agent_run_failed"
        )
        title = "Agent run completed" if run.status == "completed" else "Agent run needs attention"
        message = (
            "The agent run completed successfully."
            if run.status == "completed"
            else f"The agent run finished with status {run.status}."
        )
        await NotificationService(session).create(
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            notification_type=notification_type,
            title=title,
            message=message,
        )
        await AuditLogService(session).record(
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            action="agent_run_finish",
            target_type="agent_run",
            target_id=run.id,
            metadata={
                "status": run.status,
                "tokens_used": run.tokens_used,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "estimated_cost": (
                    float(run.estimated_cost) if run.estimated_cost is not None else None
                ),
            },
        )

        if run.status == "completed":
            await self._after_completed(run)
        else:
            # Plan 12 C3: a run that asked and then was stopped or failed. Nobody waits for an
            # answer, but the request must still be ended or it holds the workspace's open slot.
            await self._hand_over_request(run.id)

    async def _after_completed(self, run: AgentRun) -> None:
        """What a completed run hands over to. Keep the order: role (a setup run is proven,
        never auto-verified) -> a pending request (Plan 12 C3) -> auto-verify."""
        if agent_role(run.role or "developer").registers_commands:
            # A request's handler is proven by the orchestrator, under its approval rule.
            if not await self._handles_open_request(run.id):
                await self._start_setup_proof(run.id)
            return
        if await self._hand_over_request(run.id):
            # The run asked another role and its turn ended: it is not finished work, so it
            # is not verified. The run that continues the conversation is.
            return
        await self._auto_verify(run.id)

    async def _handles_open_request(self, run_id: UUID) -> bool:
        try:
            async with self.session_maker() as session:
                return await agent_requests.open_request_handled_by(session, run_id) is not None
        except Exception:
            logger.exception("agent_request_lookup_failed", agent_run_id=str(run_id))
            return False

    async def _hand_over_request(self, run_id: UUID) -> bool:
        """Plan 12 C3: give the request this run left to the orchestrator. Never fails the
        run; ``True`` when there was one."""
        # Imported here: the orchestrator imports this module (it starts runs).
        from app.services import agent_orchestration

        try:
            async with self.session_maker() as session:
                request_id = await agent_requests.pending_request_from(session, run_id)
            if request_id is None:
                return False
            agent_orchestration.start_request_driver(
                request_id, self.settings, self.session_maker
            )
        except Exception:
            logger.exception("agent_request_hand_over_failed", agent_run_id=str(run_id))
            return False
        return True

    async def _start_setup_proof(self, run_id: UUID) -> None:
        """Plan 11 B5: prove a completed setup run's proposals. Never fails the run."""
        from app.services.verification import setup_proof

        try:
            await setup_proof.start_setup_verification(self.session_maker, self.settings, run_id)
        except Exception:
            logger.exception("setup_proof_failed_to_start", agent_run_id=str(run_id))

    async def _auto_verify(self, run_id: UUID) -> None:
        """Plan 9: hand a completed run to opt-in auto-verify. Never fails the run."""
        # Imported here: the verification package imports this module (the fix agent).
        from app.services.verification import agent_link

        try:
            await agent_link.auto_verify_agent_run(self.session_maker, self.settings, run_id)
        except Exception:
            logger.exception("auto_verify_failed", agent_run_id=str(run_id))

    def _apply_estimated_cost(self, run: AgentRun) -> None:
        """Derive and store run.estimated_cost from the captured token counts + pricing map."""
        run.estimated_cost = estimate_cost(
            run.provider,
            run.model,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            total_tokens=run.tokens_used,
            overrides=self.settings.model_pricing_overrides,
        )
