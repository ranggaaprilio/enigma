"""Run guarantees that outlived queue mode (Plan 13 step D1).

Ported unchanged in what they assert from the deleted queue test files: conditional status
transitions and stop (``test_run_leases.py``), the one-active-run index and the ``create_run``
race (``test_job_queue.py``, ``test_run_leases.py``), stream catch-up (``test_worker_jobs.py``)
and the inline verification start (``test_verification_jobs.py``). Runs here execute inline.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.models import AgentEvent, AgentRun, CommandRun, Notification, User, Workspace
from app.services.agent_providers import AgentProvider, ProviderEvent
from app.services.agents import AgentRunAlreadyActiveError, AgentRuntime, AgentService
from app.services.commands import CommandRuntime, CommandService
from app.services.runtime import (
    InMemoryEventBus,
    InMemoryRunLock,
    InMemoryRunRegistry,
    run_registry,
)
from app.services.sandbox.base import RuntimeCommandResult
from app.services.verification import execution
from tests.run_fixtures import (
    db_session,
    hold_runs,
    inline_settings,
    make_run,
    make_user_and_workspace,
    seed_command_run,
    seed_run,
)
from tests.sandbox.fakes import FakeSandboxRuntime
from tests.test_verification_orchestrator import _cleanup, _run_status, _seed_with_criteria

__all__ = ["db_session"]


def agent_service(session, session_maker, **overrides) -> AgentService:
    return AgentService(
        session,
        session_maker,
        inline_settings(**overrides),
        runtime=AgentRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
    )


async def events_of(session, run_id) -> list[AgentEvent]:
    return list(
        (
            await session.scalars(
                select(AgentEvent)
                .where(AgentEvent.agent_run_id == run_id)
                .order_by(AgentEvent.created_at)
            )
        ).all()
    )


async def event_count(session, run_id) -> int:
    return await session.scalar(
        select(func.count()).select_from(AgentEvent).where(AgentEvent.agent_run_id == run_id)
    )


async def notification_count(session, user_id) -> int:
    return await session.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
    )


# ---------------------------------------------------------------------------
# Conditional state transitions
# ---------------------------------------------------------------------------


async def test_stop_is_idempotent(db_session):
    session, session_maker = db_session
    run = await seed_run(session, status="executing")
    service = agent_service(session, session_maker)

    first = await service.stop_run(run.workspace_id, run.id, run.user_id)
    second = await service.stop_run(run.workspace_id, run.id, run.user_id)

    assert first.status == second.status == "stopped"
    events = await events_of(session, run.id)
    assert [(e.event_type, e.content) for e in events] == [("status", "stopped")]
    assert await notification_count(session, run.user_id) == 1


async def test_stop_active_run_needs_no_user(db_session):
    """Plan 5 review: a verification run's fix agent must be stoppable even after its author
    lost access to the workspace (or was deleted), so the system stop checks no permission."""
    session, session_maker = db_session
    run = await seed_run(session, status="executing")
    service = agent_service(session, session_maker)

    assert await service.stop_active_run(run.id) is True
    assert await service.stop_active_run(run.id) is False  # already ended: no second event

    await session.refresh(run)
    assert run.status == "stopped"
    events = await events_of(session, run.id)
    assert [(e.event_type, e.content) for e in events] == [("status", "stopped")]


async def test_stopping_a_finished_run_is_a_clean_noop(db_session):
    session, session_maker = db_session
    run = await seed_run(session, status="completed", completed_at=datetime.now(UTC))

    result = await agent_service(session, session_maker).stop_run(
        run.workspace_id, run.id, run.user_id
    )

    assert result.status == "completed"
    assert await event_count(session, run.id) == 0


class CompletesAfterStopProvider(AgentProvider):
    """Reports ``completed`` after the run was stopped elsewhere (stop signal lost)."""

    provider_name = "mock"
    model_name = "mock-model"

    def __init__(self, stopped: asyncio.Event) -> None:
        self.stopped = stopped

    async def stream_response(self, prompt, tools, stop_event):
        yield ProviderEvent("status", "executing", {"status": "executing"})
        await self.stopped.wait()
        yield ProviderEvent("output_text", "late output", {})
        yield ProviderEvent("status", "completed", {"status": "completed"})


async def _no_baseline(*_args, **_kwargs) -> list:
    return []


async def test_a_late_provider_completion_cannot_overwrite_a_stop(db_session, monkeypatch):
    session, session_maker = db_session
    run = await seed_run(session)
    stopped = asyncio.Event()

    async def provider(*_args, **_kwargs):
        return CompletesAfterStopProvider(stopped)

    monkeypatch.setattr("app.services.agents.provider_for_run", provider)
    monkeypatch.setattr(AgentService, "_capture_baseline", _no_baseline)
    service = agent_service(session, session_maker)
    events = service.runtime.subscribe(run.id)

    task = asyncio.create_task(service._execute_run(run.id, asyncio.Event()))
    while (await asyncio.wait_for(events.get(), 2.0)).get("content") != "executing":
        pass
    # Another session stops the run; the executing task never sees the stop signal.
    async with session_maker() as other:
        await agent_service(other, session_maker).stop_run(run.workspace_id, run.id, run.user_id)
    stopped.set()
    await asyncio.wait_for(task, 2.0)

    await session.refresh(run)
    assert run.status == "stopped"
    statuses = [e.content for e in await events_of(session, run.id) if e.event_type == "status"]
    assert "completed" not in statuses


async def test_mark_error_never_overwrites_a_terminal_run(db_session):
    session, session_maker = db_session
    run = await seed_run(session, status="stopped", completed_at=datetime.now(UTC))

    await agent_service(session, session_maker)._mark_error(run.id, "boom")

    await session.refresh(run)
    assert run.status == "stopped"
    assert run.error_message is None
    assert await event_count(session, run.id) == 0


async def test_command_finish_never_overwrites_an_ended_run(db_session):
    """A run ended elsewhere (here: ``fail_active_run``) while its task still held a stale row
    stays ended: the finishing write is conditional and publishes nothing."""
    session, session_maker = db_session
    run = await seed_command_run(session)
    service = CommandService(
        session,
        session_maker,
        inline_settings(),
        runtime=CommandRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
        sandbox_runtime=FakeSandboxRuntime(),
    )
    frames = service.runtime.subscribe(run.id)

    async with session_maker() as task_session:
        stale = await task_session.get(CommandRun, run.id)  # loaded while still running
        await service.fail_active_run(run.id, "interrupted_by_restart", "gone")
        frames.get_nowait()  # the ending write's own terminal frame
        await service._mark_finished(task_session, stale, "completed", 0)

    await session.refresh(run)
    assert run.status == "error"
    assert run.exit_code is None
    assert frames.empty()


# ---------------------------------------------------------------------------
# Single-active-run partial unique index
# ---------------------------------------------------------------------------


async def test_index_rejects_a_second_active_run_in_one_workspace(db_session):
    session, _ = db_session
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    session.add(make_run(user, workspace, "thinking"))
    await session.flush()

    session.add(make_run(user, workspace, "executing"))
    with pytest.raises(IntegrityError, match="uq_agent_runs_one_active_per_workspace"):
        async with session.begin_nested():
            await session.flush()


async def test_index_allows_terminal_runs_alongside_an_active_one(db_session):
    session, _ = db_session
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    session.add_all(
        [
            make_run(user, workspace, "thinking"),
            make_run(user, workspace, "completed"),
            make_run(user, workspace, "error"),
            make_run(user, workspace, "stopped"),
        ]
    )
    await session.flush()


async def test_a_create_run_that_passes_the_precheck_still_gets_already_active(
    db_session, monkeypatch
):
    """The index is the last guard: blind the pre-insert SELECT (and use a separate in-process
    lock), and only the database can stop the second active run."""
    session, session_maker = db_session
    user, workspace = make_user_and_workspace()
    session.add_all([user, workspace])
    await session.flush()
    session.add(make_run(user, workspace, "thinking"))
    await session.commit()

    service = AgentService(session, session_maker, inline_settings(), run_lock=InMemoryRunLock())

    async def no_active_run(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "_find_active_run_id", no_active_run)

    with pytest.raises(AgentRunAlreadyActiveError):
        await service.create_run(workspace.id, user.id, "second")

    # The session survives the violation (savepoint rollback) and still sees one active run.
    active = await session.scalars(
        select(AgentRun).where(
            AgentRun.workspace_id == workspace.id,
            AgentRun.status.in_(("thinking", "executing")),
        )
    )
    assert len(active.all()) == 1


async def test_concurrent_inserts_from_two_connections_admit_exactly_one():
    """Real concurrency: two engines commit against the same workspace."""
    settings = get_settings()
    engine_a = create_async_engine(settings.database_url)
    engine_b = create_async_engine(settings.database_url)
    user, workspace = make_user_and_workspace()
    try:
        async with async_sessionmaker(engine_a, expire_on_commit=False)() as setup:
            setup.add_all([user, workspace])
            await setup.commit()

        start = asyncio.Event()

        async def insert(engine) -> bool:
            async with async_sessionmaker(engine, expire_on_commit=False)() as session:
                await start.wait()
                session.add(make_run(user, workspace, "thinking"))
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    return False
                return True

        tasks = [asyncio.create_task(insert(engine_a)), asyncio.create_task(insert(engine_b))]
        await asyncio.sleep(0)
        start.set()
        results = await asyncio.gather(*tasks)
        assert sorted(results) == [False, True]
    finally:
        async with async_sessionmaker(engine_a)() as cleanup:
            await cleanup.execute(delete(AgentRun).where(AgentRun.workspace_id == workspace.id))
            await cleanup.execute(delete(Workspace).where(Workspace.id == workspace.id))
            await cleanup.execute(delete(User).where(User.id == user.id))
            await cleanup.commit()
        await engine_a.dispose()
        await engine_b.dispose()


# ---------------------------------------------------------------------------
# create_run races
# ---------------------------------------------------------------------------


@pytest.fixture
async def committed_workspace():
    """A user + workspace committed for real, so separate connections see it."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    user, workspace = make_user_and_workspace()
    async with async_sessionmaker(engine, expire_on_commit=False)() as setup:
        setup.add_all([user, workspace])
        await setup.commit()
    try:
        yield user, workspace
    finally:
        async with async_sessionmaker(engine)() as cleanup:
            await cleanup.execute(delete(Workspace).where(Workspace.id == workspace.id))
            await cleanup.execute(delete(User).where(User.id == user.id))
            await cleanup.commit()
        await engine.dispose()


async def _create_run_on(engine, user, workspace):
    """Each caller has its own engine and its own in-process lock."""
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        service = AgentService(
            session,
            maker,
            inline_settings(),
            runtime=AgentRuntime(InMemoryRunRegistry(), InMemoryEventBus()),
            run_lock=InMemoryRunLock(),
        )
        try:
            return await service.create_run(workspace.id, user.id, "race")
        except AgentRunAlreadyActiveError as error:
            return error


async def test_two_racing_create_runs_admit_exactly_one(committed_workspace, monkeypatch):
    hold_runs(monkeypatch)
    user, workspace = committed_workspace
    settings = get_settings()
    engines = [create_async_engine(settings.database_url) for _ in range(2)]
    try:
        results = await asyncio.gather(
            *(_create_run_on(engine, user, workspace) for engine in engines)
        )
    finally:
        for engine in engines:
            await engine.dispose()

    assert sorted(type(r).__name__ for r in results) == ["AgentRun", "AgentRunAlreadyActiveError"]


async def test_create_run_serialises_on_the_workspace_advisory_lock(
    committed_workspace, monkeypatch
):
    hold_runs(monkeypatch)
    user, workspace = committed_workspace
    settings = get_settings()
    holder_engine = create_async_engine(settings.database_url)
    caller_engine = create_async_engine(settings.database_url)
    try:
        async with holder_engine.connect() as holder:
            await holder.begin()
            await holder.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"agent_run:workspace:{workspace.id}"},
            )
            attempt = asyncio.create_task(_create_run_on(caller_engine, user, workspace))
            await asyncio.sleep(0.3)
            assert not attempt.done(), "create_run did not wait for the workspace lock"
            await holder.commit()
        created = await asyncio.wait_for(attempt, 5.0)
        assert isinstance(created, AgentRun)
    finally:
        await holder_engine.dispose()
        await caller_engine.dispose()


# ---------------------------------------------------------------------------
# Stream catch-up
# ---------------------------------------------------------------------------


async def test_catch_up_sends_missed_events_while_the_run_is_still_active(db_session):
    """Events persisted between the history read and the live subscription are not lost."""
    from app.api.agents import catch_up

    session, session_maker = db_session
    run = await seed_run(session, status="executing")
    seen = AgentEvent(agent_run_id=run.id, event_type="output_text", content="a")
    missed = AgentEvent(agent_run_id=run.id, event_type="output_text", content="b")
    session.add_all([seen, missed])
    await session.commit()

    payloads, ended = await catch_up(
        session_maker, inline_settings(), run.workspace_id, run.id, run.user_id, {str(seen.id)}
    )

    assert not ended
    assert [payload["id"] for payload in payloads] == [str(missed.id)]


async def test_catch_up_reports_a_run_that_already_ended(db_session):
    from app.api.agents import catch_up

    session, session_maker = db_session
    run = await seed_run(session, status="completed", completed_at=datetime.now(UTC))
    final = AgentEvent(
        agent_run_id=run.id,
        event_type="status",
        content="completed",
        event_metadata={"status": "completed"},
    )
    session.add(final)
    await session.commit()

    payloads, ended = await catch_up(
        session_maker, inline_settings(), run.workspace_id, run.id, run.user_id, set()
    )

    assert ended
    assert [payload["id"] for payload in payloads] == [str(final.id)]


# ---------------------------------------------------------------------------
# Verification start
# ---------------------------------------------------------------------------


@pytest.fixture
async def maker():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _passing_runtime() -> FakeSandboxRuntime:
    return FakeSandboxRuntime(
        exec_handler=lambda _c: RuntimeCommandResult(exit_code=0, stdout="ok", stderr="")
    )


async def test_inline_start_drives_the_run_in_a_registered_task(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "planning", {"test_command": "pytest", "max_iterations": 1}
    )
    settings = Settings(verification_poll_seconds=0.01)
    try:
        await execution.start_verification_run(
            run.id, settings, session_maker=maker, runtime=_passing_runtime()
        )
        task = run_registry.get_task(run.id)
        assert task is not None  # the shutdown drain can see (and wait for) it
        await task

        assert await _run_status(maker, run.id) == "review"
    finally:
        await _cleanup(maker, workspace, user_id)
