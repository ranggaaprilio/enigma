"""The `/dev/*` facade's routes; its service-level behaviour is tested in
`test_workspace_services_setup.py` and `test_workspace_services_primary.py` (Plan 10, A5a).
"""

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import auth as auth_module
from app.api import dev_server as dev_server_module
from app.api.rate_limits import enforce_sandbox_rate_limit
from app.main import app
from app.models import User, Workspace
from app.services.dev_server import DevServerState
from app.services.users import DuplicateUserEmailError
from app.services.workspaces import WorkspaceNotFoundError
from tests.workspace_service_fakes import make_user, make_workspace


class FakeUserStore:
    def __init__(self, user: User | None = None) -> None:
        self.user = user

    async def get_by_email(self, email: str) -> User | None:
        return self.user if self.user and self.user.email == email else None

    async def get_by_id(self, user_id: UUID) -> User | None:
        return self.user if self.user and self.user.id == user_id else None

    async def register_user(self, email: str, name: str | None, password_hash: str) -> User:
        raise DuplicateUserEmailError


class FakeRateLimiter:
    async def check(self, email: str, request) -> None:
        return None

    async def reset(self, email: str, request) -> None:
        return None


# --- API-level fake + tests ----------------------------------------------


class FakeDevServerService:
    def __init__(self, user: User, workspace: Workspace) -> None:
        self.user = user
        self.workspace = workspace
        self.state = DevServerState(status="idle")

    async def setup(
        self, workspace_id: UUID, user_id: UUID, worktree_id: UUID | None = None
    ) -> DevServerState:
        self._ensure_workspace(workspace_id, user_id)
        self.state = DevServerState(status="installing", message="Setting up environment…")
        return self.state

    async def run(
        self, workspace_id: UUID, user_id: UUID, worktree_id: UUID | None = None
    ) -> DevServerState:
        self._ensure_workspace(workspace_id, user_id)
        self.state = DevServerState(status="installing", message="Starting app…")
        return self.state

    async def status(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        self._ensure_workspace(workspace_id, user_id)
        return self.state

    async def ensure_running(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        self._ensure_workspace(workspace_id, user_id)
        return self.state

    async def stop(self, workspace_id: UUID, user_id: UUID) -> DevServerState:
        self._ensure_workspace(workspace_id, user_id)
        self.state = DevServerState(status="stopped")
        return self.state

    def _ensure_workspace(self, workspace_id: UUID, user_id: UUID) -> None:
        if self.workspace.id != workspace_id or self.workspace.owner_id != user_id:
            raise WorkspaceNotFoundError


@pytest.fixture
def dev_server_context():
    user = make_user()
    workspace = make_workspace(user)
    service = FakeDevServerService(user, workspace)

    app.dependency_overrides[auth_module.get_user_store] = lambda: FakeUserStore(user)
    app.dependency_overrides[auth_module.get_login_rate_limiter] = lambda: FakeRateLimiter()
    app.dependency_overrides[enforce_sandbox_rate_limit] = lambda: None
    app.dependency_overrides[dev_server_module.get_dev_server_service] = lambda: service
    yield user, workspace, service
    app.dependency_overrides.clear()


async def login(client: AsyncClient) -> None:
    await client.post("/auth/login", json={"email": "owner@example.com", "password": "password"})


async def test_dev_endpoints_require_auth(dev_server_context):
    _user, workspace, _service = dev_server_context
    app.dependency_overrides[auth_module.get_user_store] = lambda: FakeUserStore(None)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/workspaces/{workspace.id}/dev/setup")

    assert response.status_code == 401


async def test_dev_workspace_ownership_is_enforced(dev_server_context):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client)
        response = await client.get(f"/workspaces/{uuid4()}/dev/status")

    assert response.status_code == 404


async def test_dev_setup_run_status_stop_round_trip(dev_server_context):
    _user, workspace, _service = dev_server_context

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client)
        prepared = await client.post(f"/workspaces/{workspace.id}/dev/setup")
        ran = await client.post(f"/workspaces/{workspace.id}/dev/run")
        status = await client.get(f"/workspaces/{workspace.id}/dev/status")
        stopped = await client.post(f"/workspaces/{workspace.id}/dev/stop")

    assert prepared.json()["status"] == "installing"
    assert ran.json() == {"ok": True, "status": "installing", "message": "Starting app…"}
    assert status.json()["status"] == "installing"
    assert stopped.json()["status"] == "stopped"


async def test_dev_ensure_endpoint(dev_server_context):
    _user, workspace, _service = dev_server_context

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client)
        response = await client.post(f"/workspaces/{workspace.id}/dev/ensure")

    assert response.status_code == 200
    body = response.json()
    assert "status" in body and "port" in body
