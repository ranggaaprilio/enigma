"""A tool's output can hold NUL bytes (a binary file, a shim, `cat` of a socket); Postgres text and
JSONB cannot. Found live (Plan 12 C8): one such tool result ended a devops run in ``error``."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.models import AgentEvent, AgentRun, User, Workspace
from app.services.agents import AgentService


@pytest.fixture
async def db_session():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    async with engine.connect() as conn:
        await conn.begin()
        session_maker = async_sessionmaker(bind=conn, expire_on_commit=False)
        async with session_maker() as session:
            await session.begin_nested()
            yield session, session_maker
            await session.rollback()
    await engine.dispose()


async def test_an_event_with_nul_bytes_is_stored_without_them(db_session):
    session, session_maker = db_session
    now = datetime.now(UTC)
    user = User(
        id=uuid4(),
        email=f"nul-{uuid4()}@example.com",
        password_hash=hash_password("password"),
        role="owner",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    workspace = Workspace(
        id=uuid4(),
        owner_id=user.id,
        name="Nul",
        slug=f"nul-{uuid4().hex[:8]}",
        default_branch="main",
        runtime="daytona",
        sandbox_id=f"sandbox-{uuid4().hex[:8]}",
        workspace_path="workspace",
        status="ready",
        created_at=now,
        updated_at=now,
    )
    session.add_all([user, workspace])
    await session.flush()
    run = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="p",
        status="executing",
        provider="mock",
        model="mock-agent",
    )
    session.add(run)
    await session.commit()

    service = AgentService(session=session, session_maker=session_maker, settings=Settings())
    event = await service._persist_event(
        session,
        run.id,
        "tool_result",
        "before\x00after",
        {"tool_call_id": "call-1", "output": "a\x00b", "nested": [{"text": "\x00x"}]},
    )

    stored = await session.get(AgentEvent, event.id)
    assert stored.content == "beforeafter"
    assert stored.event_metadata["output"] == "ab"
    assert stored.event_metadata["nested"] == [{"text": "x"}]
    assert stored.tool_call_id == "call-1"
