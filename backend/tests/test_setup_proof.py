"""Plan 11 B5: Enigma proves a setup run's proposals before a person enables them.

When a ``role="devops"`` agent run completes, a ``kind="setup"`` verification run executes the
run's (disabled) proposals in a fixed order -- clean slate, install, support services, migrate,
seed, the app, the test once -- one step per proposal, and parks at the gate. Approving enables
the proposals; rejecting leaves them disabled and stops the proof's services.

Rows are real Postgres rows (committed, cleaned up); the sandbox and the service manager are
fakes. Nothing here imports the OpenHands SDK (AGENTS.md gotcha 14).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.models import (
    AgentRun,
    CustomCommand,
    User,
    VerificationEvidence,
    VerificationRun,
    Workspace,
)
from app.services import agents as agents_service_module
from app.services.agents import AgentRuntime, AgentService
from app.services.reconciliation import reconcile_interrupted_runs
from app.services.runtime import InMemoryEventBus
from app.services.sandbox.base import RuntimeCommandResult
from app.services.service_scripts import CLEAN_SLATE_MARKER
from app.services.verification import setup_proof
from app.services.verification.orchestrator import (
    ACTIVE_STATUSES,
    PlanCriteria,
    VerificationOrchestrator,
)
from app.services.verification.setup_proof import (
    NO_PROPOSALS,
    SetupProver,
    enable_setup_proposals,
    start_setup_verification,
)
from app.services.verification.spec_link import approve_verification_run
from app.services.workspace_services import (
    WorkspaceServiceLimitError,
    WorkspaceServicePortConflictError,
)
from tests.sandbox.fakes import FakeSandboxRuntime

SETTINGS = Settings(
    verification_app_start_timeout_seconds=5, agent_setup_command_timeout_seconds=600
)


@pytest.fixture
async def maker():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def world(maker):
    user = User(
        id=uuid4(),
        email=f"{uuid4().hex}@example.com",
        password_hash="x",
        role="owner",
        is_active=True,
    )
    workspace = Workspace(
        id=uuid4(),
        owner_id=user.id,
        name="Setup",
        slug=uuid4().hex[:12],
        default_branch="main",
        runtime="opensandbox",
        status="ready",
        workspace_path="workspace",
        sandbox_id=uuid4().hex,
    )
    agent_run = AgentRun(
        id=uuid4(),
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="Prepare the environment",
        status="completed",
        provider="openhands",
        model="m",
        role="devops",
    )
    async with maker() as session:
        session.add(user)
        await session.flush()
        session.add(workspace)
        await session.flush()
        session.add(agent_run)
        await session.commit()
    yield SimpleNamespace(maker=maker, user=user, workspace=workspace, agent_run=agent_run)
    async with maker() as session:
        await session.delete(await session.get(Workspace, workspace.id))
        await session.flush()
        await session.delete(await session.get(User, user.id))
        await session.commit()


async def _propose(w, name, command, role, kind="task", port=None, *, run_id=None, enabled=False):
    async with w.maker() as session:
        row = CustomCommand(
            workspace_id=w.workspace.id,
            name=name,
            command=command,
            role=role,
            kind=kind,
            port=port,
            enabled=enabled,
            requires_confirmation=True,
            proposed_by_agent_run_id=w.agent_run.id if run_id is None else run_id,
        )
        session.add(row)
        await session.commit()
        return row


async def _full_contract(w):
    # Inserted out of order on purpose: the proof orders by role, not by creation.
    return {
        "test": await _propose(w, "tests", "pnpm test", "test"),
        "app": await _propose(w, "app", "pnpm dev", "dev", "service", 5173),
        "seed": await _propose(w, "seed", "pnpm seed", "seed"),
        "migrate": await _propose(w, "migrate", "pnpm migrate", "migrate"),
        "postgres": await _propose(w, "postgres", "pg_ctl start", "custom", "service", 5432),
        "install": await _propose(w, "install", "pnpm install", "install"),
    }


class FakeManager:
    def __init__(self, *, start_error: Exception | None = None) -> None:
        self.started: list[str] = []
        self.stopped_ports: list[list[int]] = []
        self.start_error = start_error

    async def start_for_proposal(self, workspace, command, actor_id):
        if self.start_error is not None:
            raise self.start_error
        self.started.append(command.name)
        return SimpleNamespace(id=uuid4(), status="installing")

    async def stop_on_ports(self, workspace, ports, actor_id):
        self.stopped_ports.append(sorted(ports))
        return ["the dev server"] if 5173 in ports else []


def _runtime(*, listening=(5432, 5173), exit_codes=None, outputs=None):
    """Tasks exit 0 unless ``exit_codes`` names them; ports listen when in ``listening``."""
    exit_codes = exit_codes or {}
    outputs = outputs or {}

    def handler(command: str) -> RuntimeCommandResult:
        if "ENIGMA_PORTS_EOF" in command:
            ports = [p for p in (5432, 5173) if p in listening and str(p) in command]
            return RuntimeCommandResult(exit_code=0, stdout=" ".join(map(str, ports)), stderr="")
        if CLEAN_SLATE_MARKER in command:
            return RuntimeCommandResult(
                exit_code=0, stdout=json.dumps({"killed": [4242]}), stderr=""
            )
        for needle, code in exit_codes.items():
            if needle in command:
                return RuntimeCommandResult(
                    exit_code=code, stdout=outputs.get(needle, "boom"), stderr=""
                )
        for needle, text in outputs.items():
            if needle in command:
                return RuntimeCommandResult(exit_code=0, stdout=text, stderr="")
        return RuntimeCommandResult(exit_code=0, stdout="ok", stderr="")

    return FakeSandboxRuntime(exec_handler=handler)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _orchestrator(w, runtime, manager) -> VerificationOrchestrator:
    orchestrator = VerificationOrchestrator(
        PlanCriteria(test_command=""), session_maker=w.maker, runtime=runtime
    )
    clock = Clock()
    orchestrator.setup_prover = SetupProver(
        settings=SETTINGS,
        session_maker=w.maker,
        runtime=runtime,
        manager_factory=lambda session: manager,
        sleep=clock.sleep,
        clock=clock,
    )
    return orchestrator


async def _setup_run(w, orchestrator) -> VerificationRun:
    return await orchestrator.create_run(
        w.workspace.id,
        "Setup: Prepare the environment",
        created_by=w.user.id,
        kind="setup",
        setup_agent_run_id=w.agent_run.id,
    )


async def _evidence(w, run_id) -> list[VerificationEvidence]:
    async with w.maker() as session:
        rows = await session.scalars(
            select(VerificationEvidence)
            .where(VerificationEvidence.run_id == run_id)
            .order_by(VerificationEvidence.created_at, VerificationEvidence.id)
        )
        return list(rows)


def _steps(evidence) -> list[tuple[str, str, str]]:
    return [(e.kind, e.detail.get("name") or e.detail.get("step"), e.status) for e in evidence]


def _task_commands(runtime) -> list[str]:
    return [
        call["command"]
        for call in runtime.exec_calls
        if "ENIGMA_PORTS_EOF" not in call["command"]
        and CLEAN_SLATE_MARKER not in call["command"]
    ]


# --- the proof ------------------------------------------------------------------------------------


async def test_the_proof_runs_the_contract_in_order_then_parks_at_the_gate(world):
    w = world
    await _full_contract(w)
    runtime, manager = _runtime(), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    assert _steps(await _evidence(w, run.id)) == [
        ("setup", "clean_slate", "passed"),
        ("setup", "install", "passed"),
        ("setup", "postgres", "passed"),
        ("setup", "migrate", "passed"),
        ("setup", "seed", "passed"),
        ("setup", "app", "passed"),
        ("test", "tests", "passed"),
    ]
    assert manager.started == ["postgres", "app"]
    assert manager.stopped_ports == [[5173, 5432]]
    commands = _task_commands(runtime)
    assert [c.split("-lc ", 1)[1] for c in commands] == [
        "'pnpm install'",
        "'pnpm migrate'",
        "'pnpm seed'",
        "'pnpm test'",
    ]
    # Exec hygiene: never a bare program name from the backend.
    assert all(c.startswith("/bin/sh -lc ") for c in commands)


async def test_the_clean_slate_says_what_it_stopped(world):
    w = world
    await _propose(w, "app", "pnpm dev", "dev", "service", 5173)
    runtime, manager = _runtime(), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    await orchestrator.run(w.workspace, run.id)

    clean = (await _evidence(w, run.id))[0]
    assert clean.detail["step"] == "clean_slate"
    assert clean.detail["ports"] == [5173]
    assert clean.detail["stopped_services"] == ["the dev server"]
    assert clean.detail["killed_pids"] == [4242]


async def test_a_setup_run_that_proposed_nothing_still_reaches_the_gate(world):
    w = world
    runtime, manager = _runtime(), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    [evidence] = await _evidence(w, run.id)
    assert (evidence.kind, evidence.status) == ("setup", "failed")
    assert evidence.detail["error"] == NO_PROPOSALS == "the setup run proposed no commands"
    assert runtime.exec_calls == []


async def test_a_failed_install_stops_the_proof(world):
    w = world
    await _full_contract(w)
    runtime = _runtime(exit_codes={"pnpm install": 1}, outputs={"pnpm install": "x" * 9000})
    manager = FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    evidence = await _evidence(w, run.id)
    assert _steps(evidence) == [("setup", "clean_slate", "passed"), ("setup", "install", "failed")]
    install = evidence[1]
    assert install.detail["exit_code"] == 1
    assert len(install.detail["output"]) == 8 * 1024 and install.detail["truncated"] is True
    assert manager.started == []


async def test_a_service_that_never_listens_stops_the_proof(world):
    w = world
    await _full_contract(w)
    runtime, manager = _runtime(listening=()), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    evidence = await _evidence(w, run.id)
    assert _steps(evidence)[-1] == ("setup", "postgres", "failed")
    assert "5432" in evidence[-1].detail["error"]
    assert "pnpm migrate" not in " ".join(_task_commands(runtime))


@pytest.mark.parametrize(
    "error",
    [
        WorkspaceServicePortConflictError("Port 5432 is already used by db. Stop it first."),
        WorkspaceServiceLimitError("Stop a service first (4/4 running)."),
    ],
)
async def test_a_service_that_cannot_start_is_evidence(world, error):
    w = world
    await _full_contract(w)
    runtime, manager = _runtime(), FakeManager(start_error=error)
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    last = (await _evidence(w, run.id))[-1]
    assert (last.kind, last.status) == ("setup", "failed")
    assert last.detail["error"] == str(error)


async def test_a_failing_test_does_not_fail_setup(world):
    w = world
    await _full_contract(w)
    runtime, manager = _runtime(exit_codes={"pnpm test": 1}), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    evidence = await _evidence(w, run.id)
    assert _steps(evidence)[-1] == ("test", "tests", "failed")
    assert all(e.status == "passed" for e in evidence if e.kind == "setup")


async def test_the_proof_resumes_where_it_stopped(world):
    w = world
    contract = await _full_contract(w)
    runtime, manager = _runtime(), FakeManager()
    orchestrator = _orchestrator(w, runtime, manager)
    run = await _setup_run(w, orchestrator)
    async with w.maker() as session:
        await session.execute(
            update(VerificationRun).where(VerificationRun.id == run.id).values(status="testing")
        )
        session.add_all(
            [
                VerificationEvidence(
                    run_id=run.id, kind="setup", status="passed", detail={"step": "clean_slate"}
                ),
                VerificationEvidence(
                    run_id=run.id,
                    kind="setup",
                    status="passed",
                    detail={
                        "step": "install",
                        "name": "install",
                        "command_id": str(contract["install"].id),
                    },
                ),
            ]
        )
        await session.commit()

    final = await orchestrator.drive(run.id)

    assert final.status == "review"
    assert manager.stopped_ports == []  # the clean slate is not redone
    assert "pnpm install" not in " ".join(_task_commands(runtime))
    assert _steps(await _evidence(w, run.id))[2:] == [
        ("setup", "postgres", "passed"),
        ("setup", "migrate", "passed"),
        ("setup", "seed", "passed"),
        ("setup", "app", "passed"),
        ("test", "tests", "passed"),
    ]


SECRET = "s3cr3t-token-value-123"


def _secret_env(monkeypatch):
    """Every decrypt of the workspace env yields a credential (fix 1: never passed on)."""
    from app.services import workspace_env as workspace_env_module

    async def _resolve(session, settings, workspace_id, **_kwargs):
        return {"API_TOKEN": SECRET}

    monkeypatch.setattr(workspace_env_module, "resolve", _resolve)
    monkeypatch.setattr(setup_proof, "resolve_env", _resolve)


async def test_the_proof_runs_without_workspace_secrets(world, monkeypatch):
    """Fix 1: proposal commands get only the non-secret ENIGMA_* exports; a value that still
    shows up in output (a committed .env, say) is masked."""
    w = world
    await _propose(w, "install", "cat .env", "install")
    _secret_env(monkeypatch)
    runtime = _runtime(outputs={"cat .env": f"API_TOKEN={SECRET}"})
    orchestrator = _orchestrator(w, runtime, FakeManager())
    run = await _setup_run(w, orchestrator)

    await orchestrator.run(w.workspace, run.id)

    assert all(SECRET not in json.dumps(call["env"] or {}) for call in runtime.exec_calls)
    task = next(c for c in runtime.exec_calls if c["command"].startswith("/bin/sh -lc"))
    assert "API_TOKEN" not in (task["env"] or {})
    assert any(key.startswith("ENIGMA_") for key in (task["env"] or {}))
    install = (await _evidence(w, run.id))[-1]
    assert SECRET not in install.detail["output"]
    assert install.detail["command"] == "cat .env"


async def test_a_service_error_is_redacted_too(world, monkeypatch):
    """Fix 8: ``detail.error`` is masked like the output."""
    w = world
    await _propose(w, "postgres", "pg_ctl start", "custom", "service", 5432)
    _secret_env(monkeypatch)
    manager = FakeManager(start_error=RuntimeError(f"launch failed: API_TOKEN={SECRET}"))
    orchestrator = _orchestrator(w, _runtime(), manager)
    run = await _setup_run(w, orchestrator)

    await orchestrator.run(w.workspace, run.id)

    last = (await _evidence(w, run.id))[-1]
    assert last.status == "failed" and SECRET not in last.detail["error"]


async def test_no_session_is_held_while_the_sandbox_works(world):
    """Fix 4: no DB connection is checked out during an exec or the port wait."""
    w = world
    await _full_contract(w)
    pool = w.maker.kw["bind"].sync_engine.pool
    seen: list[int] = []
    inner = _runtime()

    def handler(command: str) -> RuntimeCommandResult:
        seen.append(pool.checkedout())
        return inner._run(command)

    runtime = FakeSandboxRuntime(exec_handler=handler)
    orchestrator = _orchestrator(w, runtime, FakeManager())
    run = await _setup_run(w, orchestrator)

    final = await orchestrator.run(w.workspace, run.id)

    assert final.status == "review"
    assert seen and set(seen) == {0}


# --- start path --------------------------------------------------------------------------------


@pytest.fixture
def started(monkeypatch) -> list:
    calls: list = []

    async def fake_start(run_id, settings, **_kwargs):
        calls.append(run_id)

    monkeypatch.setattr(setup_proof, "start_verification_run", fake_start)
    return calls


async def test_a_completed_setup_run_starts_its_proof(world, started):
    w = world

    verification_id = await start_setup_verification(w.maker, SETTINGS, w.agent_run.id)

    async with w.maker() as session:
        run = await session.get(VerificationRun, verification_id)
    assert (run.kind, run.setup_agent_run_id, run.created_by) == (
        "setup",
        w.agent_run.id,
        w.user.id,
    )
    assert run.plan_ref.startswith("Setup: Prepare the environment")
    assert started == [verification_id]


@pytest.mark.parametrize("case", ["error", "stopped", "developer"])
async def test_only_a_completed_setup_run_starts_a_proof(world, started, case):
    w = world
    async with w.maker() as session:
        agent_run = await session.get(AgentRun, w.agent_run.id)
        if case == "developer":
            agent_run.role = "developer"
        else:
            agent_run.status = case
        await session.commit()

    assert await start_setup_verification(w.maker, SETTINGS, w.agent_run.id) is None
    assert started == []


async def test_a_newer_setup_proof_supersedes_one_still_in_review(world, started):
    w = world
    async with w.maker() as session:
        older = VerificationRun(
            workspace_id=w.workspace.id,
            plan_ref="Setup: before",
            status="review",
            kind="setup",
            setup_agent_run_id=w.agent_run.id,
        )
        change = VerificationRun(
            workspace_id=w.workspace.id, plan_ref="A change", status="review"
        )
        session.add_all([older, change])
        await session.commit()

    newer = await start_setup_verification(w.maker, SETTINGS, w.agent_run.id)

    async with w.maker() as session:
        assert (await session.get(VerificationRun, older.id)).status == "rejected"
        # A change run's gate is never touched by a setup proof.
        assert (await session.get(VerificationRun, change.id)).status == "review"
        assert (await session.get(VerificationRun, newer)).status == "planning"


@pytest.mark.parametrize("role", ["developer", "devops"])
async def test_a_completed_run_dispatches_by_role(monkeypatch, role):
    calls: list[str] = []

    async def setup(self, run_id):
        calls.append("setup")

    async def auto(self, run_id):
        calls.append("auto")

    monkeypatch.setattr(AgentService, "_start_setup_proof", setup)
    monkeypatch.setattr(AgentService, "_auto_verify", auto)
    service = AgentService(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        SETTINGS,
        runtime=AgentRuntime(bus=InMemoryEventBus()),
    )

    await service._after_completed(SimpleNamespace(id=uuid4(), role=role))

    # A setup run is never auto-verified; a developer run never starts a setup proof.
    assert calls == (["setup"] if role == "devops" else ["auto"])


def test_the_finaliser_hands_completed_runs_to_the_dispatch():
    import inspect

    source = inspect.getsource(agents_service_module.AgentService._record_run_finished)
    assert "self._after_completed(run)" in source
    assert "self._auto_verify(" not in source


# --- the gate ----------------------------------------------------------------------------------


async def test_approving_a_proof_enables_its_proposals(world):
    w = world
    contract = await _full_contract(w)
    earlier_run = AgentRun(
        id=uuid4(),
        workspace_id=w.workspace.id,
        user_id=w.user.id,
        prompt="older setup",
        status="completed",
        provider="openhands",
        model="m",
        role="devops",
    )
    async with w.maker() as session:
        session.add(earlier_run)
        await session.commit()
    earlier = await _propose(
        w, "app", "npm start", "dev", "service", 3000, run_id=earlier_run.id, enabled=True
    )
    human = await _propose(w, "app", "make run", "dev", "service", 8000, enabled=True)
    async with w.maker() as session:
        await session.execute(
            update(CustomCommand)
            .where(CustomCommand.id == human.id)
            .values(proposed_by_agent_run_id=None)
        )
        proof = VerificationRun(
            workspace_id=w.workspace.id,
            plan_ref="Setup",
            status="review",
            kind="setup",
            setup_agent_run_id=w.agent_run.id,
        )
        session.add(proof)
        await session.commit()

    assert await approve_verification_run(w.maker, proof.id, w.user.id) is True

    async with w.maker() as session:
        for row in contract.values():
            assert (await session.get(CustomCommand, row.id)).enabled is True
        # An earlier *agent* proposal with the same role and name is disabled, never deleted.
        assert (await session.get(CustomCommand, earlier.id)).enabled is False
        # A person's command is never touched.
        assert (await session.get(CustomCommand, human.id)).enabled is True


async def test_rejecting_a_proof_keeps_proposals_disabled_and_stops_its_services(
    world, monkeypatch
):
    w = world
    contract = await _full_contract(w)
    stopped: list = []

    async def fake_stop(session_maker, settings, run_id, **_kwargs):
        stopped.append(run_id)

    monkeypatch.setattr(setup_proof, "stop_setup_services", fake_stop)
    async with w.maker() as session:
        proof = VerificationRun(
            workspace_id=w.workspace.id,
            plan_ref="Setup",
            status="review",
            kind="setup",
            setup_agent_run_id=w.agent_run.id,
        )
        session.add(proof)
        await session.commit()

    assert await setup_proof.reject_setup_verification(w.maker, SETTINGS, proof.id) is True

    async with w.maker() as session:
        assert (await session.get(VerificationRun, proof.id)).status == "rejected"
        for row in contract.values():
            assert (await session.get(CustomCommand, row.id)).enabled is False
    assert stopped == [proof.id]


async def test_enable_without_a_setup_run_enables_nothing(world):
    w = world
    await _full_contract(w)
    async with w.maker() as session:
        proof = VerificationRun(
            workspace_id=w.workspace.id, plan_ref="Setup", status="approved", kind="setup"
        )
        session.add(proof)
        await session.flush()
        assert await enable_setup_proposals(session, proof) == 0
        await session.rollback()


# --- stop and restart ----------------------------------------------------------------------------


async def test_end_and_startup_reconciliation_cover_setup_proofs(world):
    w = world
    async with w.maker() as session:
        stopped = VerificationRun(
            workspace_id=w.workspace.id, plan_ref="Setup", status="testing", kind="setup"
        )
        orphan = VerificationRun(
            workspace_id=w.workspace.id, plan_ref="Setup 2", status="testing", kind="setup"
        )
        session.add_all([stopped, orphan])
        await session.commit()
    orchestrator = VerificationOrchestrator(PlanCriteria(test_command=""), session_maker=w.maker)

    assert await orchestrator.end(stopped.id, "rejected", ACTIVE_STATUSES) == "testing"
    result = await reconcile_interrupted_runs(w.maker, run_ids=[orphan.id])

    assert orphan.id in result.verification_run_ids
    async with w.maker() as session:
        assert (await session.get(VerificationRun, stopped.id)).status == "rejected"
        assert (await session.get(VerificationRun, orphan.id)).status == "error"


# --- the service manager's two setup entry points ---------------------------------------------


async def test_a_proposal_service_launches_without_workspace_secrets(world, monkeypatch):
    """Fix 1: ``start_for_proposal`` launches through the real ``_start_row``/``_launch`` with
    ``include_workspace_env=False`` (and so no .env file is written)."""
    from app.services import workspace_services as services_module
    from app.services.workspace_services import WorkspaceServiceManager

    w = world
    proposal = await _propose(w, "postgres", "pg_ctl start", "custom", "service", 5432)
    flags: list = []

    async def fake_prepare(*_args, include_workspace_env=True, **_kwargs):
        flags.append(include_workspace_env)
        return {"ENIGMA_WORKSPACE_ID": "x"}

    monkeypatch.setattr(services_module, "prepare_launch_env", fake_prepare)
    from tests.sandbox.fakes import FakeFileSystem

    runtime = FakeSandboxRuntime(
        filesystem=FakeFileSystem(folders={"workspace/.git"}),
        exec_handler=lambda command: RuntimeCommandResult(exit_code=0, stdout="", stderr=""),
    )
    async with w.maker() as session:
        workspace = await session.get(Workspace, w.workspace.id)
        command = await session.get(CustomCommand, proposal.id)
        manager = WorkspaceServiceManager(session, SETTINGS, runtime)
        row = await manager.start_for_proposal(workspace, command, w.user.id)
        again = await manager.start_for_proposal(workspace, command, w.user.id)

    assert row.id == again.id  # one service row per proposal
    assert flags and set(flags) == {False}
    launch = [c for c in runtime.exec_calls if "pg_ctl start" in c["command"]]
    assert launch and all(SECRET not in json.dumps(c["env"] or {}) for c in launch)
    # Started on its own (non-primary) paths: the proof's dev process is not the primary yet.
    assert f"enigma-svc-{row.id.hex}" in launch[0]["command"]


async def test_a_disabled_command_never_launches_with_workspace_secrets(world, monkeypatch):
    """Security review: a proof row is desired=True, so ensure_running (or any caller using the
    default flag) may relaunch it later; a command nobody enabled must still get no secrets."""
    from app.services import workspace_services as services_module
    from app.services.workspace_services import WorkspaceServiceManager

    w = world
    proposal = await _propose(w, "postgres", "pg_ctl start", "custom", "service", 5432)
    flags: list = []

    async def fake_prepare(*_args, include_workspace_env=True, **_kwargs):
        flags.append(include_workspace_env)
        return {"ENIGMA_WORKSPACE_ID": "x"}

    monkeypatch.setattr(services_module, "prepare_launch_env", fake_prepare)
    from tests.sandbox.fakes import FakeFileSystem

    runtime = FakeSandboxRuntime(
        filesystem=FakeFileSystem(folders={"workspace/.git"}),
        exec_handler=lambda command: RuntimeCommandResult(exit_code=0, stdout="", stderr=""),
    )
    async with w.maker() as session:
        workspace = await session.get(Workspace, w.workspace.id)
        command = await session.get(CustomCommand, proposal.id)
        manager = WorkspaceServiceManager(session, SETTINGS, runtime)
        row = await manager.start_for_proposal(workspace, command, w.user.id)
        flags.clear()
        # The default-flag path every other caller (ensure_running, start_for_command) uses.
        await manager._launch(workspace, row, w.user.id, worktree_id=None, is_primary=False)

    assert flags == [False]


@pytest.mark.parametrize(("reason", "gets_secrets"), [("additive", False), (None, True)])
async def test_a_command_enigma_approved_never_launches_with_workspace_secrets(
    world, monkeypatch, reason, gets_secrets
):
    """Plan 12 C3: a command enabled without a person was proven without the workspace's
    secrets and never gets them; one a person approved at the gate does."""
    from app.models import WorkspaceService
    from app.services import workspace_services as services_module
    from app.services.workspace_services import WorkspaceServiceManager
    from tests.sandbox.fakes import FakeFileSystem

    w = world
    proposal = await _propose(w, "redis", "redis-server", "custom", "service", 6379, enabled=True)
    flags: list = []

    async def fake_prepare(*_args, include_workspace_env=True, **_kwargs):
        flags.append(include_workspace_env)
        return {"ENIGMA_WORKSPACE_ID": "x"}

    monkeypatch.setattr(services_module, "prepare_launch_env", fake_prepare)
    runtime = FakeSandboxRuntime(
        filesystem=FakeFileSystem(folders={"workspace/.git"}),
        exec_handler=lambda command: RuntimeCommandResult(exit_code=0, stdout="", stderr=""),
    )
    async with w.maker() as session:
        session.add(
            VerificationRun(
                workspace_id=w.workspace.id,
                plan_ref="Setup: redis",
                status="approved",
                criteria={},
                kind="setup",
                setup_agent_run_id=w.agent_run.id,
                auto_approved_reason=reason,
            )
        )
        row = WorkspaceService(
            id=uuid4(),
            workspace_id=w.workspace.id,
            custom_command_id=proposal.id,
            status="stopped",
            desired=True,
        )
        session.add(row)
        await session.commit()
        workspace = await session.get(Workspace, w.workspace.id)
        manager = WorkspaceServiceManager(session, SETTINGS, runtime)
        await manager._launch(workspace, row, w.user.id, worktree_id=None, is_primary=False)

    assert flags == [gets_secrets]


async def test_launch_env_without_secrets_skips_the_env_file(world, monkeypatch):
    from app.services import workspace_env as workspace_env_module

    w = world
    _secret_env(monkeypatch)
    written: list = []

    async def fake_materialize(*_args, **_kwargs):
        written.append(True)

    monkeypatch.setattr(workspace_env_module, "materialize_env_file", fake_materialize)
    async with w.maker() as session:
        workspace = await session.get(Workspace, w.workspace.id)
        env = await workspace_env_module.prepare_launch_env(
            session,
            SETTINGS,
            object(),  # type: ignore[arg-type]
            workspace,
            checkout="workspace",
            custom_command_id=None,
            timeout=5,
            include_workspace_env=False,
        )
        default = await workspace_env_module.prepare_launch_env(
            session,
            SETTINGS,
            object(),  # type: ignore[arg-type]
            workspace,
            checkout="workspace",
            custom_command_id=None,
            timeout=5,
        )

    assert "API_TOKEN" not in env and any(k.startswith("ENIGMA_") for k in env)
    assert default["API_TOKEN"] == SECRET  # every other caller is unchanged
    assert written == [True]  # only the default call writes the .env file


async def test_stop_on_ports_stops_the_services_bound_there(world, monkeypatch):
    from app.models import WorkspaceService
    from app.services.workspace_services import WorkspaceServiceManager

    w = world
    app = await _propose(w, "app", "pnpm dev", "dev", "service", 5173, enabled=True)
    stopped: list = []

    async def fake_stop_row(self, workspace, row, user_id, is_primary):
        stopped.append((row.port, user_id))
        return row

    monkeypatch.setattr(WorkspaceServiceManager, "_stop_row", fake_stop_row)
    async with w.maker() as session:
        session.add_all(
            [
                WorkspaceService(
                    workspace_id=w.workspace.id,
                    custom_command_id=app.id,
                    status="running",
                    desired=True,
                    port=5173,
                ),
                WorkspaceService(
                    workspace_id=w.workspace.id, status="running", desired=True, port=8000
                ),
            ]
        )
        await session.commit()
        workspace = await session.get(Workspace, w.workspace.id)
        manager = WorkspaceServiceManager(session, SETTINGS, runtime=object())  # type: ignore[arg-type]
        names = await manager.stop_on_ports(workspace, {5173, 5432}, w.user.id)

    assert names == ["app"]
    assert stopped == [(5173, w.user.id)]


async def test_a_setup_proof_in_review_is_a_setup_item_in_the_queue(world):
    from app.services.dashboard import SqlAlchemyDashboardService

    w = world
    async with w.maker() as session:
        proof = VerificationRun(
            workspace_id=w.workspace.id,
            plan_ref="Setup: Prepare the environment",
            status="review",
            kind="setup",
            setup_agent_run_id=w.agent_run.id,
        )
        session.add(proof)
        await session.commit()
        [item] = await SqlAlchemyDashboardService(session).review_queue(w.user.id)

    assert (item.id, item.source) == (proof.id, "setup")


# --- review fixes: approval rules, promotion, cleanup, start failures ---------------------------


async def _proof(w, status="review", **extra) -> VerificationRun:
    async with w.maker() as session:
        proof = VerificationRun(
            workspace_id=w.workspace.id,
            plan_ref="Setup",
            status=status,
            kind="setup",
            setup_agent_run_id=w.agent_run.id,
            **extra,
        )
        session.add(proof)
        await session.commit()
        return proof


async def _record(w, run, kind, status, command=None, **detail):
    async with w.maker() as session:
        if command is not None:
            detail.setdefault("command_id", str(command.id))
            detail.setdefault("name", command.name)
            detail.setdefault("step", command.role)
        session.add(VerificationEvidence(run_id=run.id, kind=kind, status=status, detail=detail))
        await session.commit()


async def _proven(w, contract, run, *, failing=(), skip=()):
    await _record(w, run, "setup", "passed", step="clean_slate")
    for name, command in contract.items():
        if name in skip:
            continue
        kind = "test" if command.role == "test" else "setup"
        await _record(w, run, kind, "failed" if name in failing else "passed", command)


async def _blocker(w, run):
    async with w.maker() as session:
        return await setup_proof.setup_approval_blocker(
            session, await session.get(VerificationRun, run.id)
        )


async def test_a_complete_proof_may_be_approved_even_with_a_failing_test(world):
    w = world
    contract = await _full_contract(w)
    run = await _proof(w)
    await _proven(w, contract, run, failing=("test",))

    assert await _blocker(w, run) is None


@pytest.mark.parametrize(
    ("failing", "skip", "needle"),
    [
        (("install",), (), "install"),
        (("postgres",), (), "postgres"),
        ((), ("seed", "app", "test"), "seed"),
    ],
)
async def test_an_incomplete_or_failed_proof_cannot_be_approved(world, failing, skip, needle):
    """Fix 3: every install/migrate/seed passed and every service listened."""
    w = world
    contract = await _full_contract(w)
    run = await _proof(w)
    await _proven(w, contract, run, failing=failing, skip=skip)

    blocker = await _blocker(w, run)
    assert blocker is not None and needle in blocker


async def test_a_proof_of_nothing_cannot_be_approved(world):
    w = world
    run = await _proof(w)
    await _record(w, run, "setup", "failed", step="proposals", error=NO_PROPOSALS)

    assert NO_PROPOSALS in (await _blocker(w, run) or "")


async def _team_world(w):
    """A team workspace: the owner, plus a lead and a member who may drive it."""
    from app.models import Project, Team, TeamMember

    lead, member = (
        User(id=uuid4(), email=f"{uuid4().hex}@example.com", password_hash="x", role="developer",
             is_active=True)
        for _ in range(2)
    )
    async with w.maker() as session:
        session.add_all([lead, member])
        await session.flush()
        project = Project(id=uuid4(), name="P", slug=uuid4().hex[:12], created_by=w.user.id)
        session.add(project)
        await session.flush()
        team = Team(id=uuid4(), project_id=project.id, name="T", slug="t", created_by=w.user.id)
        session.add(team)
        await session.flush()
        session.add_all(
            [
                TeamMember(team_id=team.id, user_id=lead.id, role="lead"),
                TeamMember(team_id=team.id, user_id=member.id, role="member"),
            ]
        )
        workspace = await session.get(Workspace, w.workspace.id)
        workspace.team_id = team.id
        await session.commit()
    return SimpleNamespace(lead=lead, member=member, project_id=project.id)


async def _cleanup_team(w, team):
    from app.models import Project

    async with w.maker() as session:
        workspace = await session.get(Workspace, w.workspace.id)
        workspace.team_id = None
        await session.flush()
        await session.delete(await session.get(Project, team.project_id))
        for user in (team.lead, team.member):
            await session.delete(await session.get(User, user.id))
        await session.commit()


async def _gate(w, run, user, approve):
    from app.api import verification as verification_api

    async with w.maker() as session:
        return await verification_api._finalize_gate(
            w.workspace.id, run.id, user, session, approve=approve
        )


@pytest.fixture
def no_side_effects(world, monkeypatch):
    from app.services.verification import orchestrator as orchestrator_module

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(setup_proof, "stop_setup_services", nothing)
    monkeypatch.setattr(setup_proof, "promote_setup_app", nothing)
    # ``_finalize_gate`` builds its orchestrator on the app's default sessionmaker, whose pool
    # may belong to another test's event loop: point it at this test's.
    monkeypatch.setattr(orchestrator_module, "async_session_maker", world.maker)


async def test_only_the_owner_approves_a_setup_proof(world, no_side_effects):
    """Addendum: approving a setup proof is owner-only (403); reject stays any driver's."""
    from fastapi import HTTPException

    w = world
    contract = await _full_contract(w)
    team = await _team_world(w)
    try:
        for user in (team.lead, team.member):
            run = await _proof(w)
            await _proven(w, contract, run)
            with pytest.raises(HTTPException) as refused:
                await _gate(w, run, user, approve=True)
            assert refused.value.status_code == 403
            assert "owner" in refused.value.detail
            # Reject stays open to a lead or member.
            assert (await _gate(w, run, user, approve=False)).status == "rejected"
        run = await _proof(w)
        await _proven(w, contract, run)
        assert (await _gate(w, run, w.user, approve=True)).status == "approved"
    finally:
        await _cleanup_team(w, team)


async def test_the_gate_refuses_an_unproven_setup_with_409(world, no_side_effects):
    from fastapi import HTTPException

    w = world
    contract = await _full_contract(w)
    run = await _proof(w)
    await _proven(w, contract, run, failing=("install",))

    with pytest.raises(HTTPException) as refused:
        await _gate(w, run, w.user, approve=True)
    assert refused.value.status_code == 409 and "install" in refused.value.detail
    async with w.maker() as session:
        assert (await session.get(VerificationRun, run.id)).status == "review"


async def test_approval_relaunches_the_app_as_the_primary_service(world, monkeypatch):
    """Fix 2: the proof started the app on its own paths; once enabled it is the primary,
    which uses the primary's paths -- so it is stopped on its own paths and relaunched."""
    from app.models import WorkspaceService
    from app.services.service_scripts import builtin_paths, service_paths
    from app.services.workspace_services import WorkspaceServiceManager

    w = world
    contract = await _full_contract(w)
    run = await _proof(w)
    await _proven(w, contract, run)
    async with w.maker() as session:
        row = WorkspaceService(
            workspace_id=w.workspace.id,
            custom_command_id=contract["app"].id,
            status="running",
            desired=True,
            port=5173,
        )
        session.add(row)
        await session.commit()
    stops: list = []
    starts: list = []

    async def fake_stop_row(self, workspace, row, user_id, is_primary):
        stops.append((row.custom_command_id, self._paths_for(row, is_primary)))
        return row

    async def fake_run_primary_for(self, workspace, worktree_id, actor_id):
        primary = await self.primary_service(workspace)
        starts.append((primary.custom_command_id, worktree_id, actor_id))
        return primary

    monkeypatch.setattr(WorkspaceServiceManager, "_stop_row", fake_stop_row)
    monkeypatch.setattr(WorkspaceServiceManager, "run_primary_for", fake_run_primary_for)

    assert await approve_verification_run(w.maker, run.id, w.user.id) is True

    app_id = contract["app"].id
    assert stops == [(app_id, service_paths(row.id))]
    assert service_paths(row.id) != builtin_paths()
    assert starts == [(app_id, None, w.user.id)]


async def test_a_failed_promotion_never_fails_the_approval(world, monkeypatch):
    w = world
    contract = await _full_contract(w)
    run = await _proof(w)
    await _proven(w, contract, run)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("sandbox down")

    monkeypatch.setattr(setup_proof, "promote_setup_app", boom)

    assert await approve_verification_run(w.maker, run.id, w.user.id) is True
    async with w.maker() as session:
        assert (await session.get(CustomCommand, contract["app"].id)).enabled is True


async def test_stopping_a_proof_removes_the_service_rows_of_its_disabled_proposals(
    world, monkeypatch
):
    """Fix 5: reject/stop/supersede stop the proof's services and drop their rows while the
    proposals are still disabled."""
    from app.models import WorkspaceService
    from app.services.workspace_services import WorkspaceServiceManager

    w = world
    contract = await _full_contract(w)
    run = await _proof(w, status="rejected")
    async with w.maker() as session:
        for name in ("postgres", "app"):
            session.add(
                WorkspaceService(
                    workspace_id=w.workspace.id,
                    custom_command_id=contract[name].id,
                    status="running",
                    desired=True,
                )
            )
        await session.commit()
    stopped: list = []

    async def fake_stop(self, workspace, command_id):
        stopped.append(command_id)

    monkeypatch.setattr(WorkspaceServiceManager, "stop_for_command", fake_stop)

    await setup_proof.stop_setup_services(w.maker, SETTINGS, run.id, runtime=object())

    assert set(stopped) == {contract["postgres"].id, contract["app"].id}
    async with w.maker() as session:
        rows = await session.scalars(
            select(WorkspaceService).where(WorkspaceService.workspace_id == w.workspace.id)
        )
        assert [r for r in rows if r.custom_command_id in set(stopped)] == []


async def test_a_superseded_proof_has_its_services_stopped(world, started, monkeypatch):
    """Fix 6."""
    w = world
    older = await _proof(w)
    calls: list = []

    async def fake_stop(session_maker, settings, run_id, **_kwargs):
        calls.append(run_id)

    monkeypatch.setattr(setup_proof, "stop_setup_services", fake_stop)

    await start_setup_verification(w.maker, SETTINGS, w.agent_run.id)

    assert calls == [older.id]


async def test_a_proof_that_cannot_start_never_blocks_the_workspace(world, monkeypatch):
    """Fix 7: anything failing after create_run ends the run as ``error``."""
    w = world

    async def boom(*_args, **_kwargs):
        raise RuntimeError("cannot schedule")

    monkeypatch.setattr(setup_proof, "start_verification_run", boom)

    with pytest.raises(RuntimeError):
        await start_setup_verification(w.maker, SETTINGS, w.agent_run.id)

    async with w.maker() as session:
        [run] = list(
            await session.scalars(
                select(VerificationRun).where(VerificationRun.workspace_id == w.workspace.id)
            )
        )
        assert run.status == "error"
