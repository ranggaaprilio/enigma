"""Plan 11 B1: before Observe, the loop starts the workspace's dev service itself.

``ServiceAppRunner`` picks the run's checkout (the source agent run's worktree, the Spec Kit
feature worktree, else the base clone), starts the primary service there as a system caller
(``run_primary_for``: no owner check, audited as the run's creator) and waits, bounded, for the
observed port to listen. The service manager is faked here (its own tests cover launching);
the run, agent run, workflow and worktree rows are real Postgres rows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.models import (
    AgentRun,
    Project,
    SpecWorkflow,
    Team,
    TeamMember,
    User,
    VerificationRun,
    Workspace,
    WorkspaceWorktree,
)
from app.services.sandbox.base import RuntimeCommandResult
from app.services.verification.app_runner import ServiceAppRunner
from app.services.workspace_services import (
    WorkspaceServiceNotClonedError,
    WorkspaceServiceRuntimeError,
)
from tests.sandbox.fakes import FakeSandboxRuntime

PORT = 5173


@pytest.fixture
async def maker():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed(maker, *, created_by_member: bool = True, member_role: str | None = "member"):
    async with maker() as session:
        owner = User(
            id=uuid4(),
            email=f"{uuid4().hex}@example.com",
            password_hash="x",
            role="owner",
            is_active=True,
        )
        member = User(
            id=uuid4(),
            email=f"{uuid4().hex}@example.com",
            password_hash="x",
            role="developer",
            is_active=True,
        )
        workspace = Workspace(
            id=uuid4(),
            owner_id=owner.id,
            name="Observe",
            slug=uuid4().hex[:12],
            default_branch="main",
            runtime="opensandbox",
            status="ready",
            workspace_path="workspace",
            sandbox_id=uuid4().hex,
        )
        project = Project(id=uuid4(), name="P", slug=uuid4().hex[:12], created_by=owner.id)
        team = Team(id=uuid4(), project_id=project.id, name="T", slug="t", created_by=owner.id)
        workspace.team_id = team.id
        session.add_all([owner, member])
        await session.flush()
        session.add(project)
        await session.flush()
        session.add(team)
        await session.flush()
        if member_role is not None:
            session.add(TeamMember(team_id=team.id, user_id=member.id, role=member_role))
        session.add(workspace)
        await session.flush()
        worktree = WorkspaceWorktree(
            workspace_id=workspace.id,
            branch="feature/sum",
            path="worktrees/feature-sum",
            base_ref="main",
        )
        session.add(worktree)
        await session.commit()
        return SimpleNamespace(
            owner=owner,
            member=member,
            workspace=workspace,
            worktree=worktree,
            project_id=project.id,
            actor=member.id if created_by_member else None,
        )


async def _cleanup(maker, seeded) -> None:
    async with maker() as session:
        await session.delete(await session.get(Workspace, seeded.workspace.id))
        await session.flush()
        await session.delete(await session.get(Project, seeded.project_id))
        await session.flush()
        for user_id in (seeded.owner.id, seeded.member.id):
            await session.delete(await session.get(User, user_id))
        await session.commit()


@pytest.fixture
async def seed(maker):
    seeded = await _seed(maker)
    yield seeded
    await _cleanup(maker, seeded)


async def _run(maker, seed, **links) -> VerificationRun:
    async with maker() as session:
        run = VerificationRun(
            workspace_id=seed.workspace.id,
            plan_ref="spec:1",
            status="observing",
            created_by=seed.actor,
            **links,
        )
        session.add(run)
        await session.commit()
        return run


async def _agent_run(maker, seed, worktree_id, completed_at=None) -> AgentRun:
    async with maker() as session:
        run = AgentRun(
            workspace_id=seed.workspace.id,
            user_id=seed.owner.id,
            worktree_id=worktree_id,
            prompt="p",
            status="completed",
            provider="mock",
            model="mock",
            started_at=datetime.now(UTC),
            completed_at=completed_at,
        )
        session.add(run)
        await session.commit()
        return run


async def _workflow(maker, seed, worktree_path: str | None) -> SpecWorkflow:
    async with maker() as session:
        workflow = SpecWorkflow(
            workspace_id=seed.workspace.id,
            user_id=seed.owner.id,
            feature_name="Login",
            feature_slug=f"001-{uuid4().hex[:6]}",
            description="d",
            branch="001-login",
            spec_dir="specs/001-login",
            worktree_path=worktree_path,
        )
        session.add(workflow)
        await session.commit()
        return workflow


class FakeManager:
    """Stands in for ``WorkspaceServiceManager``: records the start, returns a row."""

    def __init__(
        self,
        *,
        before: tuple[str, object] = ("stopped", None),
        started_at=None,
        status: str = "installing",
        last_error: str | None = None,
        error: Exception | None = None,
    ) -> None:
        self.before = before
        self.started_at = started_at
        self.restarts: list[bool] = []
        self.status = status
        self.last_error = last_error
        self.error = error
        self.calls: list[tuple] = []

    async def primary_service(self, workspace):
        return SimpleNamespace(
            status=self.before[0], worktree_id=self.before[1], started_at=self.started_at
        )

    async def run_primary_for(self, workspace, worktree_id, actor_id, *, restart=False):
        self.calls.append((workspace.id, worktree_id, actor_id))
        self.restarts.append(restart)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            status=self.status,
            last_error=self.last_error,
            worktree_id=worktree_id,
            # A (re)launch stamps a new start time; a no-op keeps the old one.
            started_at=datetime.now(UTC) if restart else self.started_at,
        )


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _runtime(open_after_probes: int | None = 0) -> FakeSandboxRuntime:
    """A sandbox whose port scan reports ``PORT`` open after n probes (None = never)."""
    probes = {"count": 0}

    def handler(command: str) -> RuntimeCommandResult:
        if "ENIGMA_PORTS_EOF" not in command:
            return RuntimeCommandResult(exit_code=0, stdout="", stderr="")
        probes["count"] += 1
        listening = open_after_probes is not None and probes["count"] > open_after_probes
        return RuntimeCommandResult(
            exit_code=0, stdout=str(PORT) if listening else "", stderr=""
        )

    return FakeSandboxRuntime(exec_handler=handler)


def _runner(maker, manager, runtime, clock: Clock | None = None, timeout: int = 60):
    clock = clock or Clock()
    return ServiceAppRunner(
        settings=Settings(verification_app_start_timeout_seconds=timeout),
        session_maker=maker,
        runtime=runtime,
        manager_factory=lambda session: manager,
        sleep=clock.sleep,
        clock=clock,
    )


async def test_base_checkout_is_started_as_the_runs_creator(maker, seed) -> None:
    run = await _run(maker, seed)
    manager = FakeManager()

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "ready"
    assert result.started is True
    assert manager.calls == [(seed.workspace.id, None, seed.member.id)]


async def test_without_a_creator_the_owner_is_the_actor(maker) -> None:
    seeded = await _seed(maker, created_by_member=False)
    try:
        run = await _run(maker, seeded)
        manager = FakeManager()

        await _runner(maker, manager, _runtime()).ensure_app(seeded.workspace, run, PORT)

        assert manager.calls[0][2] == seeded.owner.id
    finally:
        await _cleanup(maker, seeded)


async def test_source_agent_run_worktree_is_targeted(maker, seed) -> None:
    agent_run = await _agent_run(maker, seed, seed.worktree.id)
    run = await _run(maker, seed, source_agent_run_id=agent_run.id)
    manager = FakeManager()

    await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.calls[0][1] == seed.worktree.id


async def test_spec_workflow_worktree_is_found_by_path(maker, seed) -> None:
    workflow = await _workflow(maker, seed, seed.worktree.path)
    run = await _run(maker, seed, spec_workflow_id=workflow.id)
    manager = FakeManager()

    await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.calls[0][1] == seed.worktree.id


async def test_unregistered_spec_worktree_starts_nothing(maker, seed) -> None:
    workflow = await _workflow(maker, seed, "worktrees/not-registered")
    run = await _run(maker, seed, spec_workflow_id=workflow.id)
    manager = FakeManager()

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "not_started"
    assert "feature worktree" in result.reason
    assert manager.calls == []


async def test_already_running_on_the_checkout_is_not_a_start(maker, seed) -> None:
    run = await _run(maker, seed)
    manager = FakeManager(before=("running", None), status="running")

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "ready"
    assert result.started is False


async def test_waits_for_the_port_to_listen(maker, seed) -> None:
    run = await _run(maker, seed)
    clock = Clock()

    result = await _runner(
        maker, FakeManager(), _runtime(open_after_probes=3), clock
    ).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "ready"
    assert len(clock.sleeps) == 3


async def test_a_port_that_never_listens_fails_within_the_timeout(maker, seed) -> None:
    run = await _run(maker, seed)
    clock = Clock()

    result = await _runner(
        maker, FakeManager(), _runtime(open_after_probes=None), clock, timeout=5
    ).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "failed"
    assert str(PORT) in result.reason and "5 s" in result.reason
    assert clock.now <= 6


async def test_no_dev_configuration_observes_as_before(maker, seed) -> None:
    run = await _run(maker, seed)
    manager = FakeManager(status="error", last_error="no-config")

    result = await _runner(maker, manager, _runtime(open_after_probes=None)).ensure_app(
        seed.workspace, run, PORT
    )

    assert result.outcome == "not_started"


async def test_a_service_that_errors_fails_without_waiting(maker, seed) -> None:
    run = await _run(maker, seed)
    clock = Clock()
    manager = FakeManager(status="error", last_error="env prepare failed at /home/x")

    result = await _runner(
        maker, manager, _runtime(open_after_probes=None), clock
    ).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "failed"
    assert "/home/x" not in result.reason
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "error",
    [WorkspaceServiceRuntimeError("sandbox at /var/run/x died"), WorkspaceServiceNotClonedError()],
)
async def test_a_start_error_is_a_failed_outcome(maker, seed, error) -> None:
    run = await _run(maker, seed)

    result = await _runner(maker, FakeManager(error=error), _runtime()).ensure_app(
        seed.workspace, run, PORT
    )

    assert result.outcome == "failed"
    assert "/var/run" not in result.reason


@pytest.mark.parametrize("member_role", [None, "viewer"])
async def test_a_creator_who_can_no_longer_drive_starts_nothing(maker, member_role) -> None:
    seeded = await _seed(maker, member_role=member_role)
    try:
        run = await _run(maker, seeded)
        manager = FakeManager()

        result = await _runner(maker, manager, _runtime()).ensure_app(seeded.workspace, run, PORT)

        assert result.outcome == "not_started"
        assert "can no longer drive" in result.reason
        assert manager.calls == []
    finally:
        await _cleanup(maker, seeded)


async def test_an_unexpected_start_error_is_a_failed_outcome(maker, seed) -> None:
    run = await _run(maker, seed)

    result = await _runner(
        maker, FakeManager(error=RuntimeError("audit write failed")), _runtime()
    ).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "failed"
    assert "audit" not in result.reason


async def test_a_primary_on_another_checkout_is_reported_displaced(maker, seed) -> None:
    agent_run = await _agent_run(maker, seed, seed.worktree.id)
    run = await _run(maker, seed, source_agent_run_id=agent_run.id)
    manager = FakeManager(before=("running", None))

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert result.outcome == "ready"
    assert result.displaced is True


async def test_an_installing_primary_on_the_checkout_is_not_a_start(maker, seed) -> None:
    run = await _run(maker, seed)
    manager = FakeManager(before=("installing", None), status="installing")

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert result.started is False
    assert result.displaced is False


# --- Plan 11 B6: a service older than the code is restarted --------------------------------


async def test_a_service_older_than_an_agent_run_on_the_checkout_is_restarted(maker, seed) -> None:
    from datetime import timedelta

    started = datetime.now(UTC) - timedelta(minutes=10)
    await _agent_run(maker, seed, None, completed_at=datetime.now(UTC))
    run = await _run(maker, seed)
    manager = FakeManager(before=("running", None), status="installing", started_at=started)

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.restarts == [True]
    assert result.outcome == "ready"
    assert result.restarted is True


async def test_a_service_newer_than_every_agent_run_is_left_as_found(maker, seed) -> None:
    from datetime import timedelta

    now = datetime.now(UTC)
    await _agent_run(maker, seed, None, completed_at=now - timedelta(minutes=10))
    # A newer run in *another* checkout did not touch the code this service runs.
    await _agent_run(maker, seed, seed.worktree.id, completed_at=now)
    run = await _run(maker, seed)
    manager = FakeManager(
        before=("running", None), status="running", started_at=now - timedelta(minutes=5)
    )

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.restarts == [False]
    assert result.restarted is False
    assert result.started is False


async def test_a_stopped_service_after_an_agent_run_gets_a_clean_port(maker, seed) -> None:
    """The service is down, but the agent may have left its own copy of the app on the port:
    the manager is told to clear it. Nothing was running, so it is a start, not a restart."""
    await _agent_run(maker, seed, None, completed_at=datetime.now(UTC))
    run = await _run(maker, seed)
    manager = FakeManager()

    result = await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.restarts == [True]
    assert result.restarted is False


async def test_without_any_agent_run_nothing_is_cleared(maker, seed) -> None:
    run = await _run(maker, seed)
    manager = FakeManager()

    await _runner(maker, manager, _runtime()).ensure_app(seed.workspace, run, PORT)

    assert manager.restarts == [False]
