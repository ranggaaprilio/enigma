"""Environment setup (`WorkspaceSetupService`, `POST /workspaces/{id}/services/setup`).

Ported from the `/dev/setup` facade's tests (Plan 10, A5a): setup installs the toolchain and
dependencies, never runs the app, and never marks the primary service desired.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.models import WorkspaceEnvVar
from app.services.workspace_services import WorkspaceServiceNotClonedError
from app.services.workspace_setup import WorkspaceSetupService
from app.services.workspaces import WorkspaceNotFoundError, WorkspaceSecretCipher
from app.services.worktrees import WorktreeNotFoundError
from tests.workspace_service_fakes import (
    FakeRuntime,
    FakeSandbox,
    FakeSession,
    make_user,
    make_workspace,
    make_worktree,
    registry_command,
)


def _setup(runtime: FakeRuntime, session: FakeSession) -> WorkspaceSetupService:
    return WorkspaceSetupService(session, get_settings(), runtime)


def _secret_env(session: FakeSession, value: str) -> None:
    cipher = WorkspaceSecretCipher(get_settings().workspace_env_encryption_key)
    session.env_vars.append(
        WorkspaceEnvVar(
            id=uuid4(),
            workspace_id=session.workspace.id,
            custom_command_id=None,
            key="API_KEY",
            encrypted_value=cipher.encrypt(value),
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
    )


async def test_setup_returns_no_config_without_mise_toml():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))

    state = await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    assert state.status == "no-config"
    assert all("nohup" not in command for command in runtime.commands)


async def test_setup_requires_cloned_repo():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox(set()))

    with pytest.raises(WorkspaceServiceNotClonedError):
        await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)


async def test_setup_of_another_users_workspace_is_not_found():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    with pytest.raises(WorkspaceNotFoundError):
        await _setup(runtime, FakeSession(workspace)).setup(workspace.id, uuid4())


async def test_setup_installs_deps_without_running_dev():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    state = await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    assert state.status == "installing"
    launch = next(command for command in runtime.commands if "nohup" in command)
    assert "mise install" in launch
    assert "mise run install" in launch  # project deps are installed during setup
    assert "mise.run" in launch  # auto-install of the mise binary
    assert "mise run dev" not in launch  # setup must NOT run the app
    assert "setst ready" in launch  # prepared-but-not-running, generation-guarded
    # Setup alone must not mark the dev server as desired (no auto-resume on wake).
    assert not workspace.dev_autostart


async def test_setup_does_not_relaunch_when_already_installing():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="installing",
    )

    state = await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    assert state.status == "installing"
    assert all("nohup" not in command for command in runtime.commands)


async def test_setup_does_not_relaunch_when_ready():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="ready",
    )

    state = await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    assert state.status == "ready"
    assert all("nohup" not in command for command in runtime.commands)


async def test_setup_in_a_worktree_installs_there_and_records_it():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    runtime = FakeRuntime(
        FakeSandbox({"worktrees/feature-x/.git", "worktrees/feature-x/mise.toml"})
    )

    state = await _setup(runtime, FakeSession(workspace, worktree)).setup(
        workspace.id, user.id, worktree.id
    )

    assert state.status == "installing"
    assert state.worktree_id == worktree.id
    assert state.branch == "feature-x"
    assert runtime.cwds[-1] == "worktrees/feature-x"
    assert workspace.dev_worktree_id == worktree.id


async def test_setup_unknown_worktree_raises():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    with pytest.raises(WorktreeNotFoundError):
        await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id, uuid4())


async def test_setup_uses_the_registry_install_command():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))
    entry = registry_command(workspace, role="install", command="pnpm install", cwd="frontend")

    state = await _setup(runtime, FakeSession(workspace, registry={"install": entry})).setup(
        workspace.id, user.id
    )

    assert state.status == "installing"
    launch = next(command for command in runtime.commands if "nohup" in command)
    assert "pnpm install" in launch
    assert runtime.cwds[-1] == "workspace/frontend"


async def test_setup_records_a_separate_pid_so_liveness_ignores_it():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    launch = next(command for command in runtime.commands if "nohup" in command)
    assert "echo $$ > /tmp/enigma-dev-setup.pid" in launch
    assert "/tmp/enigma-dev.pid" not in launch


async def test_mise_setup_honours_app_root():
    user = make_user()
    workspace = make_workspace(user)
    workspace.app_root = "apps/api"
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/apps/api/mise.toml"}))

    state = await _setup(runtime, FakeSession(workspace)).setup(workspace.id, user.id)

    assert state.status == "installing"
    assert runtime.cwds[-1] == "workspace/apps/api"


async def test_setup_passes_env_to_runtime_exec():
    """Injection happens exclusively through the runtime's `env` parameter -- a secret value
    must never appear in the launched script body (`runtime.commands`)."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))
    session = FakeSession(workspace)
    secret_value = "sk-live-abcdef1234567890"
    _secret_env(session, secret_value)

    await _setup(runtime, session).setup(workspace.id, user.id)

    # Epic 13: every launch also carries ENIGMA_WORKSPACE_ID/ENIGMA_BRANCH -- assert the
    # user's own value survives untouched rather than pinning the exact dict.
    assert runtime.envs[-1]["API_KEY"] == secret_value
    assert all(secret_value not in command for command in runtime.commands)


async def test_error_state_log_tail_is_redacted():
    """The log tail reaches the browser as the error state's message, so it must be redacted
    exactly like every other log surface."""
    user = make_user()
    workspace = make_workspace(user)
    secret_value = "sk-live-abcdef1234567890"
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git"}),
        tail_output=f"connecting with API_KEY={secret_value}\n",
    )
    session = FakeSession(workspace)
    _secret_env(session, secret_value)

    tail = await _setup(runtime, session).read_log_tail(workspace)

    assert secret_value not in tail
    assert "[redacted]" in tail
