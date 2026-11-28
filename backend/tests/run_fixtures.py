"""Shared run fixtures: a rolled-back database session, seeded users/workspaces/runs, and the
queue-mode test doubles that tests outside the queue test files still use.

Moved out of ``test_job_queue.py``, ``test_worker_jobs.py`` and ``test_run_leases.py`` (Plan 13,
step D0) so those files can be deleted without breaking the modules that import from them.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.models import AgentRun, CommandRun, CustomCommand, User, Workspace
from app.services.agents import AgentRuntime
from app.services.commands import CommandRuntime
from app.services.reaper import reap_expired_leases
from app.services.runtime import InMemoryEventBus, InMemoryRunRegistry


def queue_settings(**overrides) -> Settings:
    overrides.setdefault("run_execution_mode", "queue")
    return Settings(
        agent_allow_mock_provider=True,
        agent_provider="mock",
        openhands_llm_base_url=None,
        openhands_llm_api_key=None,
        openhands_llm_model=None,
        openai_api_key=None,
        **overrides,
    )


@pytest.fixture
async def db_session():
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    async with engine.connect() as conn:
        await conn.begin()
        session_maker = async_sessionmaker(bind=conn, expire_on_commit=False)
        async with session_maker() as session:
            await session.begin_nested()
            yield session, session_maker
            await session.rollback()
    await engine.dispose()


def make_user_and_workspace() -> tuple[User, Workspace]:
    now = datetime.now(UTC)
    user = User(
        id=uuid4(),
        email=f"jobs-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("password"),
        role="owner",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    workspace = Workspace(
        id=uuid4(),
        owner_id=user.id,
        name="Demo",
        slug=f"demo-{uuid4().hex[:8]}",
        repo_url="https://github.com/example/demo",
        default_branch="main",
        runtime="daytona",
        sandbox_id=f"sandbox-{uuid4().hex[:8]}",
        workspace_path="workspace",
        status="ready",
        created_at=now,
        updated_at=now,
    )
    return user, workspace


def make_run(user: User, workspace: Workspace, status: str = "thinking") -> AgentRun:
    return AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="do things",
        status=status,
        provider="mock",
        model="mock-model",
    )


class FakeDispatcher:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.agent_runs: list = []
        self.command_runs: list = []
        self.spec_finalizes: list = []

    async def enqueue_agent_run(self, run_id) -> None:
        if self.fail:
            raise ConnectionError("redis is down")
        self.agent_runs.append(run_id)

    async def enqueue_command_run(self, run_id) -> None:
        if self.fail:
            raise ConnectionError("redis is down")
        self.command_runs.append(run_id)

    async def enqueue_spec_finalize(self, phase_id, run_id) -> None:
        if self.fail:
            raise ConnectionError("redis is down")
        self.spec_finalizes.append((phase_id, run_id))


async def seed(session) -> tuple[User, Workspace]:
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    return user, workspace


def make_ctx(session_maker, job_try: int = 1, **settings_overrides) -> dict:
    settings = queue_settings(worker_id="worker-a", **settings_overrides)
    return {
        "job_try": job_try,
        "settings": settings,
        "session_maker": session_maker,
        "agent_runtime": AgentRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
    }


async def seed_run(session, status: str = "thinking", **fields) -> AgentRun:
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    run = make_run(user, workspace, status)
    for name, value in fields.items():
        setattr(run, name, value)
    session.add(run)
    await session.commit()
    return run


class FakeDaytona:
    async def close(self) -> None:
        return None


async def seed_command_run(session, status: str = "running", **fields) -> CommandRun:
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    command = CustomCommand(workspace_id=workspace.id, name=f"c-{uuid4().hex[:6]}", command="ls")
    session.add(command)
    await session.flush()
    run = CommandRun(
        custom_command_id=command.id,
        workspace_id=workspace.id,
        user_id=user.id,
        status=status,
        output="",
        **fields,
    )
    session.add(run)
    await session.commit()
    return run


def runtimes() -> tuple[AgentRuntime, CommandRuntime]:
    return (
        AgentRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
        CommandRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
    )


async def reap(session_maker):
    agent_rt, command_rt = runtimes()
    return await reap_expired_leases(
        session_maker, queue_settings(), agent_runtime=agent_rt, command_runtime=command_rt
    )
