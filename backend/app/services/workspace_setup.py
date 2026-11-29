"""Prepare a workspace's environment (toolchain + dependencies) without starting the app.

`POST /workspaces/{id}/services/setup`. The install pipeline that used to live in the
pre-Epic-11 `/dev/setup` facade (`DevServerService.setup`), moved here unchanged (Plan 10, A5a).

Setup only ever touches `workspace.dev_worktree_id`, never `desired`/`workspace_services`:
running the app is an explicit, separate action (`WorkspaceServiceManager.start`). Starting any
service installs inline (`WorkspaceServiceManager._launch`); this is the "install first, run
later" path the create-workspace wizard and the repository connect flow kick off.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import CustomCommand, Workspace, WorkspaceWorktree
from app.services.audit import AuditLogService
from app.services.git_providers import redact_secrets
from app.services.preview import COMMON_PREVIEW_PORTS
from app.services.run_paths import join_subpath, validate_relative_subpath
from app.services.sandbox import SandboxRuntime, SandboxRuntimeError, get_sandbox_runtime
from app.services.sandbox_probe import port_is_open
from app.services.service_scripts import (
    build_mise_setup_script,
    build_registry_script,
    builtin_paths,
)
from app.services.workspace_env import (
    EnvPrepareError,
    load_all_values,
    prepare_launch_env,
    redactable_env_values,
)
from app.services.workspace_services import (
    WorkspaceServiceManager,
    WorkspaceServiceNotClonedError,
    WorkspaceServiceRuntimeError,
    _has_mise_config,
    _is_cloned,
)
from app.services.worktrees import WorktreeNotFoundError


@dataclass(frozen=True)
class EnvironmentState:
    status: str
    port: int | None = None
    message: str | None = None
    # The worktree the environment belongs to (None = base clone) and its branch.
    worktree_id: UUID | None = None
    branch: str | None = None


class WorkspaceSetupService:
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

    async def setup(
        self, workspace_id: UUID, user_id: UUID, worktree_id: UUID | None = None
    ) -> EnvironmentState:
        """Prepare a worktree: install the mise toolchain + project dependencies,
        then stop at `ready`. This does NOT run the app and does NOT mark it as
        desired — actually running the dev task is an explicit user action."""
        workspace = await self._manager.get_workspace_for(workspace_id, user_id)
        cwd, branch, resolved_id = await self._resolve_worktree(workspace, worktree_id)

        # Skip a re-install only when the prepared/running environment already belongs
        # to the requested worktree; a different worktree needs its own dependencies
        # installed into its own working directory.
        current = await self._read_status(workspace)
        if workspace.dev_worktree_id == resolved_id and current in {
            "installing",
            "ready",
            "running",
        }:
            state = await self._resolve_state(workspace, current)
            return await self._with_worktree(workspace, state)

        return await self._launch_setup(workspace, user_id, cwd, resolved_id, branch)

    async def read_log_tail(self, workspace: Workspace, lines: int = 40) -> str:
        paths = builtin_paths()
        command = (
            f"echo '=== mise install (binary) ==='; "
            f"tail -n {lines} {paths.mise_install_log} 2>/dev/null; "
            f"echo '=== setup (mise install / dev) ==='; "
            f"tail -n {lines} {paths.log} 2>/dev/null"
        )
        try:
            result = await self.runtime.exec(
                workspace,
                command,
                cwd=workspace.workspace_path,
                timeout=self.settings.dev_server_command_timeout_seconds,
            )
        except SandboxRuntimeError:
            return ""
        tail = (result.stdout or "").strip()[-2000:]
        # This tail reaches the browser as a state message, so it must be redacted exactly
        # like every other log surface.
        env = await load_all_values(self.session, self.settings, workspace.id)
        return redact_secrets(tail, *redactable_env_values(env))

    def _entry_cwd(self, workspace: Workspace, checkout: str, entry: CustomCommand | None) -> str:
        """Compose ``<checkout>/<app_root>/<entry.cwd>`` for a registry-driven launch."""
        return join_subpath(
            checkout,
            validate_relative_subpath(getattr(workspace, "app_root", None)),
            validate_relative_subpath(getattr(entry, "cwd", None)) if entry else None,
        )

    async def _ensure_runnable(
        self,
        workspace: Workspace,
        checkout: str,
        launch_cwd: str | None = None,
        *,
        require_mise: bool = True,
    ) -> EnvironmentState | None:
        fs = await self.runtime.fs(workspace)
        if not await _is_cloned(fs, checkout):
            raise WorkspaceServiceNotClonedError
        if require_mise:
            candidates = [launch_cwd] if launch_cwd and launch_cwd != checkout else []
            candidates.append(checkout)
            for directory in candidates:
                if await _has_mise_config(fs, directory):
                    break
            else:
                return EnvironmentState(
                    status="no-config",
                    message="No mise.toml found in the repository.",
                )
        return None

    async def _launch_setup(
        self,
        workspace: Workspace,
        user_id: UUID,
        cwd: str,
        worktree_id: UUID | None,
        branch: str,
    ) -> EnvironmentState:
        """Install the toolchain + dependencies in the background, ending at `ready`."""
        entry = await self._manager._registry_command(workspace, "install")
        launch_cwd = self._entry_cwd(workspace, cwd, entry)
        blocked = await self._ensure_runnable(
            workspace, cwd, launch_cwd, require_mise=entry is None
        )
        if blocked is not None:
            return blocked

        # Only one dev environment is live per sandbox, so preparing a different worktree
        # first stops whatever is serving the old one.
        if workspace.dev_worktree_id != worktree_id:
            await self._manager.kill_primary(workspace)

        primary_row = await self._manager.primary_service(workspace)
        try:
            env = await prepare_launch_env(
                self.session,
                self.settings,
                self.runtime,
                workspace,
                checkout=cwd,
                custom_command_id=entry.id if entry else None,
                timeout=self.settings.dev_server_command_timeout_seconds,
                service_id=primary_row.id,
                branch=branch,
            )
        except EnvPrepareError as error:
            return EnvironmentState(status="error", message=str(error))

        paths = builtin_paths()
        try:
            gen = uuid4().hex
            script = (
                build_registry_script(
                    paths, gen, command="", install_command=entry.command, serve=False
                )
                if entry
                else build_mise_setup_script(
                    paths,
                    gen,
                    mise_auto_install=self.settings.mise_auto_install,
                    mise_install_url=self.settings.mise_install_url,
                )
            )
            await self.runtime.exec(
                workspace,
                script,
                cwd=launch_cwd,
                env=env or None,
                timeout=self.settings.dev_server_command_timeout_seconds,
            )
        except SandboxRuntimeError as error:
            raise WorkspaceServiceRuntimeError(str(error)) from error

        workspace.dev_worktree_id = worktree_id
        await self._commit_workspace(workspace)
        await AuditLogService(self.session).record(
            user_id=user_id,
            workspace_id=workspace.id,
            action="dev_server_setup",
            target_type="dev_server",
            target_id=workspace.id,
            metadata={"worktree_id": str(worktree_id) if worktree_id else None},
        )
        return EnvironmentState(
            status="installing",
            message="Setting up environment…",
            worktree_id=worktree_id,
            branch=branch,
        )

    async def _commit_workspace(self, workspace: Workspace) -> None:
        if not all(hasattr(self.session, method) for method in ("add", "commit")):
            return
        self.session.add(workspace)
        await self.session.commit()

    async def _resolve_worktree(
        self, workspace: Workspace, worktree_id: UUID | None
    ) -> tuple[str, str, UUID | None]:
        if worktree_id is None:
            return workspace.workspace_path, workspace.default_branch, None
        row = await self.session.get(WorkspaceWorktree, worktree_id)
        if row is None or row.workspace_id != workspace.id:
            raise WorktreeNotFoundError
        return row.path, row.branch, row.id

    async def _with_worktree(
        self, workspace: Workspace, state: EnvironmentState
    ) -> EnvironmentState:
        if state.worktree_id is not None or state.branch is not None:
            return state
        try:
            _, branch, resolved_id = await self._resolve_worktree(
                workspace, workspace.dev_worktree_id
            )
        except WorktreeNotFoundError:
            branch, resolved_id = workspace.default_branch, None
        return replace(state, worktree_id=resolved_id, branch=branch)

    async def _resolve_state(self, workspace: Workspace, raw: str) -> EnvironmentState:
        if raw == "running":
            port = await self._resolved_port(workspace)
            if port is not None:
                return EnvironmentState(status="running", port=port)
            return EnvironmentState(status="starting", message="Starting dev server…")
        if raw == "installing":
            return EnvironmentState(status="installing", message="Setting up environment…")
        if raw == "launching":
            return EnvironmentState(status="installing", message="Starting app…")
        if raw == "ready":
            return EnvironmentState(
                status="ready",
                message="Environment ready. Click Run App to start.",
            )
        if raw == "no-dev-task":
            return EnvironmentState(
                status="no-dev-task",
                message="mise.toml has no 'dev' task to run.",
            )
        if raw == "error":
            tail = await self.read_log_tail(workspace)
            message = "Environment setup failed."
            if tail:
                message = f"Environment setup failed:\n{tail}"
            return EnvironmentState(status="error", message=message)
        if raw == "stopped":
            return EnvironmentState(status="stopped")
        return EnvironmentState(status="idle")

    async def _read_status(self, workspace: Workspace) -> str:
        paths = builtin_paths()
        try:
            result = await self.runtime.exec(
                workspace,
                f"cat {paths.status} 2>/dev/null || echo none",
                cwd=workspace.workspace_path,
                timeout=self.settings.dev_server_command_timeout_seconds,
            )
        except SandboxRuntimeError as error:
            raise WorkspaceServiceRuntimeError(str(error)) from error
        return (result.stdout or "").strip() or "none"

    async def _resolved_port(self, workspace: Workspace) -> int | None:
        entry = await self._manager._registry_command(workspace, "dev")
        declared = getattr(entry, "port", None) if entry else None
        if declared and await port_is_open(self.runtime, workspace, declared):
            return declared
        for port in self.common_ports:
            if await port_is_open(self.runtime, workspace, port):
                return port
        return None
