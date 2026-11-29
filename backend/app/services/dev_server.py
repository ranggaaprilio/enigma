"""Compatibility facade over `/workspaces/{id}/dev/*`.

Epic 11 replaces the single-slot dev server with N tracked `workspace_services` rows
(`services/workspace_services.py`). `run`/`status`/`ensure_running`/`stop` here all delegate to
that manager's *primary* row — the workspace's enabled `role='dev'` registry command if one
exists, else the built-in mise service. `setup()` delegates to `WorkspaceSetupService`
(`services/workspace_setup.py`, `POST /workspaces/{id}/services/setup`).

Plan 10 A5b deletes this module once nothing calls `/dev/*`.
"""

from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Workspace, WorkspaceService, WorkspaceWorktree
from app.services.preview import COMMON_PREVIEW_PORTS
from app.services.sandbox import SandboxRuntime, get_sandbox_runtime
from app.services.workspace_services import (
    WorkspaceServiceManager,
    WorkspaceServiceNotClonedError,
    WorkspaceServiceRuntimeError,
    WorkspaceServiceWorkspacePathError,
)
from app.services.workspace_setup import EnvironmentState, WorkspaceSetupService
from app.services.workspaces import WorkspaceNotFoundError

logger = structlog.get_logger(__name__)


class DevServerWorkspacePathError(Exception):
    pass


class DevServerNotClonedError(Exception):
    pass


class DevServerRuntimeError(Exception):
    pass


# The facade answers in the same shape the setup service does.
DevServerState = EnvironmentState


class DevServerService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        runtime: SandboxRuntime | None = None,
        common_ports: tuple[int, ...] = COMMON_PREVIEW_PORTS,
    ) -> None:
        self.session = session
        self.settings = settings
        self.runtime = runtime or get_sandbox_runtime()
        self.common_ports = common_ports
        self._manager = WorkspaceServiceManager(session, settings, self.runtime, common_ports)
        self._setup = WorkspaceSetupService(session, settings, self.runtime, common_ports)

    async def setup(
        self, workspace_id: UUID, user_id: UUID, worktree_id: UUID | None = None
    ) -> DevServerState:
        return await self._call(self._setup.setup, workspace_id, user_id, worktree_id)

    # ------------------------------------------------------------------
    # run / status / ensure_running / stop: delegate to the primary service row.
    # ------------------------------------------------------------------

    async def run(
        self, workspace_id: UUID, user_id: UUID, worktree_id: UUID | None = None
    ) -> DevServerState:
        row = await self._call(self._manager.run_primary, workspace_id, user_id, worktree_id)
        return await self._state_from_row(workspace_id, user_id, row)

    async def status(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        row = await self._call(self._manager.status_primary, workspace_id, user_id)
        return await self._state_from_row(workspace_id, user_id, row)

    async def ensure_running(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        row = await self._call(self._manager.ensure_running_primary, workspace_id, user_id)
        return await self._state_from_row(workspace_id, user_id, row)

    async def stop(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        row = await self._call(self._manager.stop_primary, workspace_id, user_id)
        return await self._state_from_row(workspace_id, user_id, row)

    async def _call(self, method, *args):
        try:
            return await method(*args)
        except WorkspaceServiceWorkspacePathError as error:
            raise DevServerWorkspacePathError from error
        except WorkspaceServiceNotClonedError as error:
            raise DevServerNotClonedError from error
        except WorkspaceServiceRuntimeError as error:
            raise DevServerRuntimeError(str(error)) from error

    async def _state_from_row(
        self, workspace_id: UUID, user_id: UUID, row: WorkspaceService
    ) -> DevServerState:
        workspace = await self._get_workspace(workspace_id, user_id)
        status, message = await self._dev_server_status(workspace, row)
        port = row.port if row.status == "running" else None
        # `worktree_id=None` legitimately means "the base clone", so the branch is resolved
        # either way — the response always names the branch being served.
        branch = await self._branch_for(workspace, row.worktree_id)
        return DevServerState(
            status=status,
            port=port,
            message=message,
            worktree_id=row.worktree_id,
            branch=branch,
        )

    async def _dev_server_status(
        self, workspace: Workspace, row: WorkspaceService
    ) -> tuple[str, str | None]:
        """Map a `WorkspaceService` row back to the pre-Epic-11 `DevServerStatus` vocabulary.

        `installing`/`starting`/`running`/`error`/`exited` are carried on the row itself, but
        `idle`/`ready`/`stopped` all collapse to the same DB status (`stopped`) — Epic 11 has no
        use for that pre-launch distinction, so it is recovered from `_raw_status`, the raw
        sandbox status token the manager's probe stashes on the row (not a mapped column; the
        same non-persisted-attribute pattern `PreviewSession.branch` already uses).
        """
        if row.status == "error":
            if row.last_error == "no-config":
                return "no-config", "No mise.toml found in the repository."
            if row.last_error == "no-dev-task":
                return "no-dev-task", "mise.toml has no 'dev' task to run."
            tail = await self._setup.read_log_tail(workspace)
            message = "Environment setup failed."
            if tail:
                message = f"Environment setup failed:\n{tail}"
            return "error", message
        if row.status == "exited":
            message = (
                f"Process exited (code {row.exit_code})." if row.exit_code is not None else None
            )
            return "stopped", message
        if row.status in ("installing", "starting", "running"):
            return row.status, None
        raw = getattr(row, "_raw_status", None)
        if raw == "ready":
            return "ready", "Environment ready. Click Run App to start."
        if raw == "stopped":
            return "stopped", None
        return "idle", None

    async def _branch_for(self, workspace: Workspace, worktree_id: UUID | None) -> str:
        if worktree_id is None:
            return workspace.default_branch
        row = await self.session.get(WorkspaceWorktree, worktree_id)
        if row is None or row.workspace_id != workspace.id:
            return workspace.default_branch
        return row.branch

    async def _get_workspace(self, workspace_id: UUID, user_id: UUID) -> Workspace:
        workspace = await self.session.get(Workspace, workspace_id)
        if workspace is None or workspace.owner_id != user_id:
            raise WorkspaceNotFoundError
        if not workspace.sandbox_id:
            raise DevServerWorkspacePathError
        return workspace
