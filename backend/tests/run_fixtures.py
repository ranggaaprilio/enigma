"""Shared run fixtures: a rolled-back database session, seeded users/workspaces/runs, and the
inline run harness.

Moved out of the queue test files in Plan 13 step D0; the inline harness (``inline_settings``,
``hold_runs``, ``execute_run``) replaced the queue one in step D1.
"""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.models import AgentRun, CommandRun, CustomCommand, User, Workspace
from app.services.agents import AgentRuntime, AgentService
from app.services.commands import CommandService
from app.services.runtime import InMemoryEventBus, InMemoryRunRegistry


def inline_settings(**overrides) -> Settings:
    """Settings for driving runs in tests: the mock provider, no LLM configured."""
    return Settings(
        agent_allow_mock_provider=True,
        agent_provider="mock",
        openhands_llm_base_url=None,
        openhands_llm_api_key=None,
        openhands_llm_model=None,
        openai_api_key=None,
        **overrides,
    )


def hold_runs(monkeypatch) -> None:
    """``create_run`` commits the row and registers its task, but the task does nothing: the
    run stays ``thinking`` / ``running`` and never races the test."""

    async def held(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(AgentService, "_execute_run", held)
    monkeypatch.setattr(CommandService, "_execute_run", held)


async def execute_run(session_maker, run_id, settings: Settings | None = None) -> str:
    """Execute a seeded agent run to its end the way an inline task does; returns its status."""
    async with session_maker() as session:
        service = AgentService(
            session,
            session_maker,
            settings or inline_settings(),
            runtime=AgentRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
        )
        await service._execute_run(run_id, asyncio.Event())
    async with session_maker() as session:
        return (await session.get(AgentRun, run_id)).status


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


async def seed(session) -> tuple[User, Workspace]:
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    return user, workspace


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
