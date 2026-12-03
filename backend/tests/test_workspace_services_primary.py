"""The primary service (`WorkspaceServiceManager.*_primary`): the workspace's enabled
`role='dev'` command, else the built-in mise `dev` task.

Ported from the `/dev/*` facade's tests (Plan 10, A5a). The facade mapped rows onto its own
status words (`idle`, `ready`, ...); these assert on the row itself, and on
`environment_from_primary` where the facade reported the environment.
"""

from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.services.workspace_services import WorkspaceServiceManager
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


def _manager(runtime: FakeRuntime, session: FakeSession) -> WorkspaceServiceManager:
    return WorkspaceServiceManager(session, get_settings(), runtime)


def _launches(runtime: FakeRuntime) -> list[str]:
    return [command for command in runtime.commands if "nohup" in command]


# --- run -----------------------------------------------------------------------------------


async def test_run_launches_dev_task_and_marks_desired():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    row = await _manager(runtime, FakeSession(workspace)).run_primary(workspace.id, user.id)

    assert row.status == "installing"
    launch = _launches(runtime)[0]
    assert "mise run dev" in launch
    assert "mise run install" in launch  # deps re-checked on every run (idempotent)
    # Running the app marks it desired so it auto-resumes after a sandbox wake.
    assert row.desired
    assert workspace.dev_autostart


async def test_run_no_ops_when_already_running():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        open_ports={5173},
    )

    row = await _manager(runtime, FakeSession(workspace)).run_primary(workspace.id, user.id)

    assert row.status == "running"
    assert row.port == 5173
    assert not _launches(runtime)
    assert workspace.dev_autostart


async def test_run_in_feature_worktree_uses_its_path_and_installs_deps():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    runtime = FakeRuntime(
        FakeSandbox({"worktrees/feature-x/.git", "worktrees/feature-x/mise.toml"})
    )

    row = await _manager(runtime, FakeSession(workspace, worktree)).run_primary(
        workspace.id, user.id, worktree.id
    )

    assert row.status == "installing"
    assert row.worktree_id == worktree.id
    # The dev task is launched in the worktree's working directory…
    launch_idx = next(i for i, c in enumerate(runtime.commands) if "nohup" in c)
    assert runtime.cwds[launch_idx] == "worktrees/feature-x"
    launch = runtime.commands[launch_idx]
    assert "mise run dev" in launch
    # …and a feature worktree installs its own project deps before serving.
    assert "mise run install" in launch
    assert workspace.dev_autostart
    assert workspace.dev_worktree_id == worktree.id


async def test_run_switching_worktree_stops_previous_server():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    # A dev server is already running for the base clone (dev_worktree_id is None).
    runtime = FakeRuntime(
        FakeSandbox({"worktrees/feature-x/.git", "worktrees/feature-x/mise.toml"}),
        status_value="running",
        open_ports={5173},
    )

    row = await _manager(runtime, FakeSession(workspace, worktree)).run_primary(
        workspace.id, user.id, worktree.id
    )

    # Switching worktrees kills the running dev server before launching the new one.
    assert any("pkill" in c and "ise run dev" in c for c in runtime.commands)
    assert _launches(runtime)
    assert row.worktree_id == worktree.id
    assert workspace.dev_worktree_id == worktree.id


async def test_run_unknown_worktree_raises():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    with pytest.raises(WorktreeNotFoundError):
        await _manager(runtime, FakeSession(workspace)).run_primary(
            workspace.id, user.id, uuid4()
        )


# --- status --------------------------------------------------------------------------------


async def test_status_reports_running_worktree_branch():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    workspace.dev_worktree_id = worktree.id
    runtime = FakeRuntime(
        FakeSandbox({"worktrees/feature-x/.git"}),
        status_value="running",
        open_ports={5173},
    )
    manager = _manager(runtime, FakeSession(workspace, worktree))

    row = await manager.status_primary(workspace.id, user.id)

    assert row.status == "running"
    assert row.port == 5173
    assert row.worktree_id == worktree.id
    assert await manager._branch_for(workspace, row.worktree_id) == "feature-x"


async def test_status_reports_base_branch_when_no_worktree():
    user = make_user()
    workspace = make_workspace(user)  # dev_worktree_id defaults to None (base clone)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git"}),
        status_value="running",
        open_ports={5173},
    )
    manager = _manager(runtime, FakeSession(workspace))

    row = await manager.status_primary(workspace.id, user.id)

    assert row.worktree_id is None
    assert await manager._branch_for(workspace, row.worktree_id) == "main"


async def test_status_running_without_open_port_is_starting():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git"}),
        status_value="running",
        open_ports=set(),
    )

    row = await _manager(runtime, FakeSession(workspace)).status_primary(workspace.id, user.id)

    assert row.status == "starting"


async def test_status_no_dev_task_is_an_error_naming_it():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}), status_value="no-dev-task")

    row = await _manager(runtime, FakeSession(workspace)).status_primary(workspace.id, user.id)

    assert row.status == "error"
    assert row.last_error == "no-dev-task"


async def test_status_ready_is_reported_as_the_environment_state():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}), status_value="ready")
    manager = _manager(runtime, FakeSession(workspace))

    row = await manager.status_primary(workspace.id, user.id)

    environment = manager.environment_from_primary(row)
    assert environment["status"] == "ready"
    assert "Run App" in environment["message"]


async def test_status_prefers_the_port_the_dev_command_declares():
    """First-match probing would report 5173 and hide an API on 8000."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git"}), status_value="running", open_ports={5173, 8000}
    )
    entry = registry_command(workspace, role="dev", command="uvicorn app.main:app", port=8000)

    row = await _manager(runtime, FakeSession(workspace, registry={"dev": entry})).status_primary(
        workspace.id, user.id
    )

    assert row.status == "running"
    assert row.port == 8000


# --- stop ----------------------------------------------------------------------------------


async def test_stop_issues_pkill():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))

    row = await _manager(runtime, FakeSession(workspace)).stop_primary(workspace.id, user.id)

    assert row.status == "stopped"
    assert not row.desired
    assert any(
        "pkill" in command and "ise run dev" in command for command in runtime.commands
    )


# --- ensure_running (auto-resume on wake) --------------------------------------------------


async def test_ensure_does_not_start_when_not_desired():
    """A workspace whose dev server was never started must not be auto-launched."""
    user = make_user()
    workspace = make_workspace(user)  # dev_autostart defaults falsy
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="none",
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "stopped"
    assert not _launches(runtime)


async def test_ensure_relaunches_when_desired_but_down():
    """Desired + down (status gone after wake) → relaunch the dev server."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="none",
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "installing"
    assert any("mise run dev" in command for command in _launches(runtime))


async def test_ensure_no_op_when_already_running():
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        open_ports={5173},
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "running"
    assert row.port == 5173
    assert not _launches(runtime)


async def test_ensure_waits_when_process_alive_but_port_not_bound():
    """Stale 'running' status with no open port but a live process → don't double-launch."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        open_ports=set(),
        dev_process_alive=True,
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "starting"
    assert not _launches(runtime)


async def test_ensure_relaunches_when_status_stale_but_process_dead():
    """Stale 'running' status after wake (process dead, no port) → relaunch."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        open_ports=set(),
        dev_process_alive=False,
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "installing"
    assert any("mise run dev" in command for command in _launches(runtime))


async def test_ensure_does_not_relaunch_on_error_status():
    """A surfaced setup error must not trigger a relaunch storm."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="error",
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "error"
    assert not _launches(runtime)


# --- Epic 10: the registry drives what runs ------------------------------------------------


async def test_run_uses_the_registry_dev_command_without_a_mise_config():
    """The acceptance criterion: a repo with no mise.toml can still be served."""
    user = make_user()
    workspace = make_workspace(user)
    # Note: no mise.toml anywhere in the sandbox.
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))
    entry = registry_command(
        workspace, role="dev", command="uvicorn app.main:app --port 8000", cwd="backend"
    )

    row = await _manager(runtime, FakeSession(workspace, registry={"dev": entry})).run_primary(
        workspace.id, user.id
    )

    assert row.status == "installing"
    launch = _launches(runtime)[0]
    assert "uvicorn app.main:app --port 8000" in launch
    assert "mise run dev" not in launch
    # The command runs in its own working directory, not the checkout root.
    assert runtime.cwds[-1] == "workspace/backend"


async def test_run_composes_app_root_with_the_command_cwd():
    user = make_user()
    workspace = make_workspace(user)
    workspace.app_root = "apps"
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))
    entry = registry_command(workspace, role="dev", command="pnpm dev", cwd="web")

    await _manager(runtime, FakeSession(workspace, registry={"dev": entry})).run_primary(
        workspace.id, user.id
    )

    assert runtime.cwds[-1] == "workspace/apps/web"


async def test_run_without_a_registry_entry_still_uses_mise():
    """Existing workspaces must behave exactly as they did before the migration."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    row = await _manager(runtime, FakeSession(workspace)).run_primary(workspace.id, user.id)

    assert row.status == "installing"
    assert "mise run dev" in _launches(runtime)[0]
    assert runtime.cwds[-1] == "workspace"


# --- process tracking: registry launches must be stoppable and detectable ------------------


async def test_registry_dev_launch_records_its_pid_and_stop_kills_that_tree():
    """`pkill -f 'mise run dev'` never matched a `sh -lc 'pnpm dev'` launch, so Stop orphaned
    the server and `ensure_running` then started a second one on top of it."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))
    entry = registry_command(workspace, role="dev", command="pnpm dev")
    manager = _manager(runtime, FakeSession(workspace, registry={"dev": entry}))

    await manager.run_primary(workspace.id, user.id)
    assert "echo $$ > /tmp/enigma-dev.pid" in _launches(runtime)[0]

    await manager.stop_primary(workspace.id, user.id)
    stop = runtime.commands[-1]
    # Children first, then the wrapper — a killed `sh -c` must not leave its server behind.
    assert "killtree" in stop and "pgrep -P" in stop
    assert "/tmp/enigma-dev.pid" in stop and "/tmp/enigma-dev-setup.pid" in stop
    assert stop.rstrip().endswith("echo stopped > /tmp/enigma-dev.status")


async def test_liveness_check_reads_the_pid_file_before_the_legacy_pgrep():
    user = make_user()
    workspace = make_workspace(user)
    workspace.dev_autostart = True
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        dev_process_alive=True,
    )

    row = await _manager(runtime, FakeSession(workspace)).ensure_running_primary(
        workspace.id, user.id
    )

    assert row.status == "starting"
    probe = next(command for command in runtime.commands if "ENIGMA_PROBE_EOF" in command)
    assert "/tmp/enigma-dev.pid" in probe
    # A recycled PID that now belongs to something else must not count as our server — the
    # probe script only counts a pid alive when its own argv mentions this token.
    assert "'enigma-dev'" in probe
    assert not _launches(runtime)


# --- working directories: app_root and the install entry's own cwd -------------------------


async def test_mise_run_honours_app_root_when_the_config_lives_in_the_app_package():
    """A monorepo with `apps/api/mise.toml` and no root config: the terminal and command runs
    already start in apps/api, so the mise default must run (and look for config) there too."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.app_root = "apps/api"
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/apps/api/mise.toml"}))

    row = await _manager(runtime, FakeSession(workspace)).run_primary(workspace.id, user.id)

    assert row.status == "installing"
    assert "mise run dev" in _launches(runtime)[0]
    assert runtime.cwds[-1] == "workspace/apps/api"


async def test_mise_run_with_app_root_still_accepts_a_root_config():
    """mise resolves config upward from the cwd, so a root mise.toml serves an app_root too."""
    user = make_user()
    workspace = make_workspace(user)
    workspace.app_root = "apps/api"
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    row = await _manager(runtime, FakeSession(workspace)).run_primary(workspace.id, user.id)

    assert row.status == "installing"
    assert runtime.cwds[-1] == "workspace/apps/api"


async def test_worktree_run_installs_in_the_install_entrys_own_directory():
    """install=`pnpm install` at the repo root + dev=`pnpm dev` in apps/web: the install must
    run at the root (as Setup runs it), not inside apps/web."""
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    runtime = FakeRuntime(FakeSandbox({"worktrees/feature-x/.git"}))
    dev = registry_command(workspace, role="dev", command="pnpm dev", cwd="apps/web")
    install = registry_command(workspace, role="install", command="pnpm install")
    session = FakeSession(workspace, worktree, registry={"dev": dev, "install": install})

    await _manager(runtime, session).run_primary(workspace.id, user.id, worktree.id)

    launch = _launches(runtime)[0]
    assert runtime.cwds[-1] == "worktrees/feature-x/apps/web"
    # The whole script is single-quoted for `nohup sh -c`, so inner quotes are escaped; check
    # the shape rather than the literal quoting.
    assert "( cd " in launch and "worktrees/feature-x'" in launch
    assert launch.index("( cd ") < launch.index("pnpm install") < launch.index("pnpm dev")


async def test_worktree_run_skips_the_cd_when_install_and_dev_share_a_directory():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    runtime = FakeRuntime(FakeSandbox({"worktrees/feature-x/.git"}))
    dev = registry_command(workspace, role="dev", command="pnpm dev", cwd="web")
    install = registry_command(workspace, role="install", command="pnpm install", cwd="web")
    session = FakeSession(workspace, worktree, registry={"dev": dev, "install": install})

    await _manager(runtime, session).run_primary(workspace.id, user.id, worktree.id)

    launch = _launches(runtime)[0]
    assert "( cd " not in launch
    assert "pnpm install" in launch


# --- run_primary_for (system callers: the verification loop, Plan 11 B1) -------------------


async def test_run_primary_for_needs_no_owner_and_audits_the_actor(monkeypatch):
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))
    audited: list[dict] = []

    async def record(self, **kwargs):
        audited.append(kwargs)

    monkeypatch.setattr("app.services.workspace_services.AuditLogService.record", record)
    actor = uuid4()  # a team member who is not the owner

    row = await _manager(runtime, FakeSession(workspace)).run_primary_for(
        workspace, None, actor
    )

    assert row.status == "installing"
    assert _launches(runtime)
    assert [entry["user_id"] for entry in audited] == [actor]
    assert audited[0]["action"] == "service_start"


async def test_run_primary_for_targets_the_worktree():
    user = make_user()
    workspace = make_workspace(user)
    worktree = make_worktree(workspace)
    runtime = FakeRuntime(
        FakeSandbox({"worktrees/feature-x/.git", "worktrees/feature-x/mise.toml"})
    )

    row = await _manager(runtime, FakeSession(workspace, worktree)).run_primary_for(
        workspace, worktree.id, user.id
    )

    assert row.worktree_id == worktree.id
    assert workspace.dev_worktree_id == worktree.id


async def test_run_primary_for_refuses_a_workspace_without_a_sandbox():
    from app.services.workspace_services import WorkspaceServiceWorkspacePathError

    user = make_user()
    workspace = make_workspace(user)
    workspace.sandbox_id = None
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    with pytest.raises(WorkspaceServiceWorkspacePathError):
        await _manager(runtime, FakeSession(workspace)).run_primary_for(
            workspace, None, user.id
        )


async def test_run_primary_for_restart_kills_and_relaunches_on_the_same_checkout():
    """Plan 11 B6: the caller knows the code changed; a plain run would be a no-op."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(
        FakeSandbox({"workspace/.git", "workspace/mise.toml"}),
        status_value="running",
        open_ports={5173},
    )
    manager = _manager(runtime, FakeSession(workspace))
    row = await manager.run_primary(workspace.id, user.id)
    assert row.status == "running" and not _launches(runtime)

    row = await manager.run_primary_for(workspace, None, user.id, restart=True)

    commands = runtime.commands
    kill = next(i for i, c in enumerate(commands) if "pkill" in c)
    # Whatever else listens on the app's port (a copy an agent started by hand) goes too,
    # before the launch: otherwise the new process cannot bind.
    free = next(i for i, c in enumerate(commands) if "ENIGMA_CLEAN_SLATE" in c)
    assert commands[free].rstrip().endswith(" 5173")
    launch = commands.index(_launches(runtime)[0])
    assert kill < free < launch
    assert row.worktree_id is None


async def test_run_primary_for_restart_on_a_stopped_service_is_a_plain_start():
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git", "workspace/mise.toml"}))

    row = await _manager(runtime, FakeSession(workspace)).run_primary_for(
        workspace, None, user.id, restart=True
    )

    assert row.status == "installing"
    assert len(_launches(runtime)) == 1


async def test_run_primary_for_restart_clears_the_port_of_a_stopped_registry_app():
    """The service is down but something still listens on the app's port (an agent's own
    copy): it is stopped before the launch, or the launch cannot bind."""
    user = make_user()
    workspace = make_workspace(user)
    runtime = FakeRuntime(FakeSandbox({"workspace/.git"}))
    entry = registry_command(workspace, role="dev", command="uvicorn app.main:app --port 8000")
    session = FakeSession(workspace, registry={"dev": entry})

    await _manager(runtime, session).run_primary_for(workspace, None, user.id, restart=True)

    commands = runtime.commands
    free = next(i for i, c in enumerate(commands) if "ENIGMA_CLEAN_SLATE" in c)
    assert commands[free].rstrip().endswith(" 8000")
    assert free < commands.index(_launches(runtime)[0])
