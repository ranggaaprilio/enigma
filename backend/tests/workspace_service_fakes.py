"""Fakes for the primary (built-in or `role='dev'`) service and environment setup tests.

A sandbox runtime that answers the status/probe/port scripts from a few knobs, and a session
that answers the handful of queries `WorkspaceServiceManager` and `WorkspaceSetupService` make.
Moved from the removed `/dev/*` facade's tests (Plan 10, A5).
"""

import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

from app.core.security import hash_password
from app.models import (
    CustomCommand,
    User,
    Workspace,
    WorkspaceEnvVar,
    WorkspaceService,
    WorkspaceWorktree,
)
from app.services.sandbox import RuntimeCommandResult


class FakeFileInfo:
    def __init__(self, is_dir: bool) -> None:
        self.is_dir = is_dir


class FakeFs:
    def __init__(self, existing: set[str]) -> None:
        self.existing = existing

    async def get_file_info(self, path: str) -> FakeFileInfo:
        if path not in self.existing:
            raise FileNotFoundError(path)
        return FakeFileInfo(is_dir=path.endswith("/.git"))


class FakeSandbox:
    def __init__(self, existing: set[str]) -> None:
        self.fs = FakeFs(existing)


class FakeRuntime:
    def __init__(
        self,
        sandbox: FakeSandbox,
        *,
        status_value: str = "none",
        open_ports: set[int] | None = None,
        dev_process_alive: bool = False,
        tail_output: str = "",
    ) -> None:
        self.sandbox = sandbox
        self.status_value = status_value
        self.open_ports = open_ports or set()
        self.dev_process_alive = dev_process_alive
        self.tail_output = tail_output
        self.commands: list[str] = []
        self.cwds: list[str | None] = []
        self.envs: list[dict | None] = []

    async def fs(self, workspace) -> FakeFs:
        return self.sandbox.fs

    async def exec(self, workspace, command, *, cwd=None, env=None, timeout=None):
        self.commands.append(command)
        self.cwds.append(cwd)
        self.envs.append(env)
        if "mise install (binary)" in command:
            return RuntimeCommandResult(exit_code=0, stdout=self.tail_output, stderr="")
        if "ENIGMA_PROBE_EOF" in command:
            return self._probe_response(command)
        if "ENIGMA_PORTS_EOF" in command:
            return self._port_scan_response(command)
        if command.startswith("cat "):
            return RuntimeCommandResult(exit_code=0, stdout=f"{self.status_value}\n", stderr="")
        if "pgrep" in command:
            # `_dev_process_alive` reads the pgrep exit code from stdout ("0" = alive).
            return RuntimeCommandResult(
                exit_code=0,
                stdout="0\n" if self.dev_process_alive else "1\n",
                stderr="",
            )
        if "python3 -c" in command:
            for port in self.open_ports:
                if f"127.0.0.1',{port}" in command:
                    return RuntimeCommandResult(exit_code=0, stdout="", stderr="")
            return RuntimeCommandResult(exit_code=1, stdout="", stderr="")
        return RuntimeCommandResult(exit_code=0, stdout="", stderr="")

    def _probe_response(self, command: str) -> RuntimeCommandResult:
        """`service_scripts.build_probe_script` embeds one `probe(id, status_path, pid_path,
        grep_token, port, health_path)` call per row it wants a status for. This fake answers
        every row identically from its own `status_value`/`dev_process_alive`/`open_ports`
        knobs, which is enough because these tests only ever probe a single (the primary) row
        at a time. `health_path` is captured but ignored -- these tests emit 4-field lines
        (health defaults to "unknown"), since none of them exercise the health probe itself
        (see test_service_health.py for that)."""
        lines = []
        for row_id, port_token in re.findall(
            r"probe\('([^']*)', '[^']*', '[^']*', '[^']*', (None|\d+), (?:None|'[^']*')\)", command
        ):
            pid_alive = 1 if self.dev_process_alive else 0
            if port_token == "None":
                port_open = 0
            else:
                port_open = 1 if int(port_token) in self.open_ports else 0
            lines.append(f"{row_id} {self.status_value} {pid_alive} {port_open}")
        stdout = ("\n".join(lines) + "\n") if lines else ""
        return RuntimeCommandResult(exit_code=0, stdout=stdout, stderr="")

    def _port_scan_response(self, command: str) -> RuntimeCommandResult:
        """`sandbox_probe._build_port_scan_script`'s heredoc, used by port discovery."""
        match = re.search(r"ports = \[([^\]]*)\]", command)
        candidates = (
            [int(token) for token in match.group(1).split(",") if token.strip()]
            if match
            else []
        )
        matched = [port for port in candidates if port in self.open_ports]
        return RuntimeCommandResult(
            exit_code=0, stdout=" ".join(str(port) for port in matched) + "\n", stderr=""
        )


class FakeScalars:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def scalars(self) -> FakeScalars:
        return FakeScalars(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def all(self) -> list:
        # Epic 13's build_template_context does a multi-column select (WorkspaceService,
        # CustomCommand); these tests never populate that joined query (see `execute` above),
        # so this is always `[]` here -- present only so `.all()` doesn't raise.
        return self._rows


class FakeSession:
    def __init__(
        self,
        workspace: Workspace,
        worktree: WorkspaceWorktree | None = None,
        registry: dict[str, CustomCommand] | None = None,
    ) -> None:
        self.workspace = workspace
        self.worktree = worktree
        # Registry entries keyed by lifecycle role, as WorkspaceServiceManager._registry_command
        # looks them up. Empty (the default) means "no run configuration" — the mise path.
        self.registry = registry or {}
        # WorkspaceService rows created by WorkspaceServiceManager during a test, keyed by id.
        self.services: dict[UUID, WorkspaceService] = {}
        # Seeded by tests that want env vars injected/redacted.
        self.env_vars: list[WorkspaceEnvVar] = []

    async def get(self, model, pk):
        if self.workspace.id == pk:
            return self.workspace
        if self.worktree is not None and self.worktree.id == pk:
            return self.worktree
        if pk in self.services:
            return self.services[pk]
        for entry in self.registry.values():
            if entry.id == pk:
                return entry
        return None

    async def execute(self, statement):
        compiled = statement.compile()
        params = compiled.params
        froms = statement.get_final_froms()
        # A joined FROM (Epic 13's build_template_context: workspace_services outerjoin
        # custom_commands) has no single `.name` -- these tests exercise the primary
        # service's script/pid behaviour, not sibling-service template context, so an empty
        # result is the correct answer (no services -> no per-service ENIGMA_* exports).
        table_name = getattr(froms[0], "name", None) if froms else None

        if table_name == "custom_commands":
            role = params.get("role_1")
            entry = self.registry.get(role) if role is not None else None
            return FakeResult([entry] if entry is not None else [])

        if table_name == "workspace_services":
            rows = list(self.services.values())
            if "workspace_id_1" in params:
                rows = [r for r in rows if r.workspace_id == params["workspace_id_1"]]
            if "custom_command_id_1" in params:
                rows = [r for r in rows if r.custom_command_id == params["custom_command_id_1"]]
            elif "custom_command_id IS NULL" in str(compiled):
                rows = [r for r in rows if r.custom_command_id is None]
            if "id_1" in params:
                rows = [r for r in rows if r.id != params["id_1"]]
            if "worktree_id_1" in params:
                rows = [r for r in rows if r.worktree_id == params["worktree_id_1"]]
            if "status_1" in params:
                allowed = params["status_1"]
                rows = [r for r in rows if r.status in allowed]
            rows.sort(key=lambda r: r.created_at or datetime.min.replace(tzinfo=UTC))
            return FakeResult(rows)

        if table_name == "workspace_env_vars":
            rows = list(self.env_vars)
            if "workspace_id_1" in params:
                rows = [r for r in rows if r.workspace_id == params["workspace_id_1"]]
            if "custom_command_id_1" in params:
                rows = [r for r in rows if r.custom_command_id == params["custom_command_id_1"]]
            elif "custom_command_id IS NULL" in str(compiled):
                rows = [r for r in rows if r.custom_command_id is None]
            return FakeResult(rows)

        return FakeResult([])

    def add(self, obj: object) -> None:
        if isinstance(obj, WorkspaceService):
            self.services[obj.id] = obj

    async def flush(self) -> None:
        pass

    async def commit(self) -> None:
        pass

    async def refresh(self, obj: object) -> None:
        pass

    async def delete(self, obj: object) -> None:
        if isinstance(obj, WorkspaceService):
            self.services.pop(obj.id, None)


def make_worktree(workspace: Workspace, *, branch: str = "feature-x") -> WorkspaceWorktree:
    return WorkspaceWorktree(
        id=uuid4(),
        workspace_id=workspace.id,
        branch=branch,
        path=f"worktrees/{branch}",
        base_ref="main",
        is_base=False,
        status="active",
    )


def make_workspace(user: User) -> Workspace:
    now = datetime.now(UTC)
    return Workspace(
        id=uuid4(),
        owner_id=user.id,
        name="Demo",
        slug="demo",
        repo_url="https://github.com/example/demo",
        default_branch="main",
        runtime="daytona",
        sandbox_id="sandbox-demo",
        workspace_path="workspace",
        status="ready",
        created_at=now,
        updated_at=now,
    )


def make_user() -> User:
    now = datetime.now(UTC)
    return User(
        id=uuid4(),
        email="owner@example.com",
        password_hash=hash_password("password"),
        role="owner",
        is_active=True,
        created_at=now,
        updated_at=now,
    )



def registry_command(
    workspace: Workspace,
    *,
    role: str,
    command: str,
    cwd: str | None = None,
    port: int | None = None,
) -> CustomCommand:
    now = datetime.now(UTC)
    return CustomCommand(
        id=uuid4(),
        workspace_id=workspace.id,
        name=role,
        command=command,
        role=role,
        kind="task",
        cwd=cwd,
        port=port,
        enabled=True,
        sort_order=0,
        requires_confirmation=False,
        created_at=now,
        updated_at=now,
    )
