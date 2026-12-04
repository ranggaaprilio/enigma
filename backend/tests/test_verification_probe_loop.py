"""Plan 11 B6: API probes inside the verification loop.

Probes run in the observe step. Failed probes are treated like a failed test (with iterations
left and a fixer the run goes to ``fixing``); ``observation_failed`` never blocks.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.models import CustomCommand
from app.services.sandbox.base import RuntimeCommandResult
from app.services.verification.app_runner import AppStart
from app.services.verification.orchestrator import PlanCriteria, Step, VerificationOrchestrator
from tests.sandbox.fakes import FakeSandboxRuntime
from tests.test_verification_fixer import FakeFixer
from tests.test_verification_orchestrator import (
    FakeAppRunner,
    _cleanup,
    _evidence,
    _run_status,
    _seed_with_criteria,
)


@pytest.fixture
async def maker():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


PROBES = [
    {"method": "POST", "path": "/users", "expect_status": 201, "body": {"name": "ada"}},
    {"method": "GET", "path": "/users/1", "expect_status": 200},
]


def _criteria(**overrides) -> dict:
    return {"test_command": "pytest", "observe_port": 8000, "probes": PROBES, **overrides}


class App:
    """The tenant app behind the preview: broken until ``fixed``; counts page fetches."""

    def __init__(self, fixed: bool = True, reachable: bool = True) -> None:
        self.fixed = fixed
        self.reachable = reachable
        self.pages = 0
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.reachable:
            raise httpx.ConnectError("connection refused")
        self.requests.append(f"{request.method} {request.url.path}")
        if request.url.path in ("", "/"):
            self.pages += 1
            return httpx.Response(200, text="<title>App</title>")
        if request.method == "POST":
            return httpx.Response(201 if self.fixed else 500, json={"id": 1})
        return httpx.Response(200, json={"id": 1, "name": "ada"})


def _orchestrator(maker, app, fixer=None) -> VerificationOrchestrator:
    return VerificationOrchestrator(
        PlanCriteria("ignored"),
        session_maker=maker,
        runtime=FakeSandboxRuntime(
            exec_handler=lambda _c: RuntimeCommandResult(exit_code=0, stdout="ok", stderr="")
        ),
        observe_transport=httpx.MockTransport(app),
        fixer=fixer,
    )


def _observations(evidence):
    probes = [ev for ev in evidence if ev.kind == "observation" and "probes" in ev.detail]
    pages = [ev for ev in evidence if ev.kind == "observation" and "probes" not in ev.detail]
    return probes, pages


async def test_passing_probes_and_the_page_are_both_recorded(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(maker, "testing", _criteria())
    app = App()
    try:
        final = await _orchestrator(maker, app).drive(run.id)

        assert final.status == "review"
        probes, pages = _observations(await _evidence(maker, run.id))
        assert [ev.status for ev in probes] == ["passed"]
        assert (probes[0].detail["passed"], probes[0].detail["total"]) == (2, 2)
        assert [ev.status for ev in pages] == ["passed"]
        # Probes first, in order, then the page.
        assert app.requests[:2] == ["POST /users", "GET /users/1"]
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_failed_probes_without_iterations_left_go_to_the_gate(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(maker, "testing", _criteria())
    fixer = FakeFixer(maker)
    try:
        final = await _orchestrator(maker, App(fixed=False), fixer).drive(run.id)

        assert final.status == "review"
        assert fixer.started == []
        probes, pages = _observations(await _evidence(maker, run.id))
        assert [ev.status for ev in probes] == ["failed"]
        assert len(pages) == 1  # the page is still observed for the reviewer
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_failed_probes_without_a_fixer_go_to_the_gate(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "testing", _criteria(max_iterations=3)
    )
    try:
        final = await _orchestrator(maker, App(fixed=False)).drive(run.id)

        assert final.status == "review"
        assert final.iteration == 0  # probing again without a change would prove nothing
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_failed_probes_hand_off_to_one_fix_then_retest_and_reprobe(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "testing", _criteria(max_iterations=2)
    )
    app = App(fixed=False)
    seen: list = []

    class RecordingFixer(FakeFixer):
        async def start(self, workspace, run, failing):
            seen.append(failing)
            return await super().start(workspace, run, failing)

    fixer = RecordingFixer(maker)
    orch = _orchestrator(maker, app, fixer)
    try:
        assert await orch.advance(run.id) is Step.CONTINUE  # the test passes
        assert await orch.advance(run.id) is Step.CONTINUE  # the probes fail
        assert await _run_status(maker, run.id) == "fixing"
        assert app.pages == 0  # the page waits for the round that reaches the gate

        assert await orch.advance(run.id) is Step.WAIT  # one fix agent run
        [failing] = seen
        assert failing.kind == "observation"
        assert [p["passed"] for p in failing.detail["probes"]] == [False, True]

        [(agent_run_id, _)] = fixer.started
        fixer.statuses[agent_run_id] = "completed"
        app.fixed = True
        final = await orch.drive(run.id)

        assert final.status == "review"
        assert final.iteration == 1
        evidence = await _evidence(maker, run.id)
        probes, pages = _observations(evidence)
        assert sorted(ev.status for ev in probes) == ["failed", "passed"]
        assert len(pages) == 1
        assert [ev.status for ev in evidence if ev.kind == "test"] == ["passed", "passed"]
        assert len(fixer.started) == 1
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_an_unreachable_service_never_blocks_or_starts_a_fix(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "testing", _criteria(max_iterations=3, observe_port=None)
    )
    async with maker() as session:
        session.add(
            CustomCommand(
                workspace_id=workspace.id,
                name="app",
                command="uvicorn app:app",
                role="dev",
                kind="service",
                port=8000,
                enabled=True,
                sort_order=1,
            )
        )
        await session.commit()
    fixer = FakeFixer(maker)
    try:
        final = await _orchestrator(maker, App(reachable=False), fixer).drive(run.id)

        assert final.status == "review"
        assert fixer.started == []
        probes, pages = _observations(await _evidence(maker, run.id))
        assert [ev.status for ev in probes] == ["observation_failed"]
        assert pages == []  # no observe_port: only the probes use the dev command's port
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_probes_use_the_dev_commands_port_and_start_the_app_there(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "observing", _criteria(observe_port=None)
    )
    async with maker() as session:
        session.add_all(
            [
                CustomCommand(
                    workspace_id=workspace.id,
                    name="proposed",
                    command="x",
                    role="dev",
                    kind="service",
                    port=9999,
                    enabled=False,
                    sort_order=0,
                ),
                CustomCommand(
                    workspace_id=workspace.id,
                    name="app",
                    command="uvicorn app:app",
                    role="dev",
                    kind="service",
                    port=8123,
                    enabled=True,
                    sort_order=1,
                ),
            ]
        )
        await session.commit()
    app = App()
    orch = _orchestrator(maker, app)
    runner = FakeAppRunner(AppStart("ready", started=True), [])
    orch.app_runner = runner
    try:
        final = await orch.drive(run.id)

        assert final.status == "review"
        assert runner.calls == [8123]
        probes, pages = _observations(await _evidence(maker, run.id))
        assert probes[0].status == "passed"
        assert probes[0].detail["port"] == 8123
        assert probes[0].detail["app_started"] is True
        assert pages == []
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_without_any_port_the_probes_are_not_observed(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "observing", _criteria(observe_port=None, max_iterations=3)
    )
    app = App()
    try:
        final = await _orchestrator(maker, app, FakeFixer(maker)).drive(run.id)

        assert final.status == "review"
        [ev] = await _evidence(maker, run.id)
        assert (ev.kind, ev.status) == ("observation", "observation_failed")
        assert ev.detail["error"] == "no port to probe"
        assert app.requests == []
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_a_failed_app_start_is_one_evidence_for_page_and_probes(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(maker, "observing", _criteria())
    app = App()
    orch = _orchestrator(maker, app, FakeFixer(maker))
    orch.app_runner = FakeAppRunner(AppStart("failed", "port 8000 never listened"), [])
    try:
        final = await orch.drive(run.id)

        assert final.status == "review"
        [ev] = await _evidence(maker, run.id)
        assert ev.status == "observation_failed"
        assert ev.detail["error"] == "port 8000 never listened"
        assert ev.detail["probes"] == []
        assert app.requests == []
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_a_refused_fix_for_failed_probes_reaches_the_gate_instead_of_looping(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(
        maker, "testing", _criteria(max_iterations=5, observe_port=None)
    )
    async with maker() as session:
        session.add(
            CustomCommand(
                workspace_id=workspace.id, name="app", command="x", role="dev",
                kind="service", port=8000, enabled=True, sort_order=1,
            )
        )
        await session.commit()
    app = App(fixed=False)
    orch = _orchestrator(maker, app, FakeFixer(maker, refuse="an enforcing budget is over"))
    try:
        steps = 0
        while await orch.advance(run.id) is not Step.DONE:
            steps += 1
            assert steps < 10, "the run loops between observing and fixing"

        assert await _run_status(maker, run.id) == "review"
        evidence = await _evidence(maker, run.id)
        assert [ev.status for ev in evidence if ev.kind == "fix"] == ["error"]
        probes, _ = _observations(evidence)
        assert [ev.status for ev in probes] == ["failed", "failed"]
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_the_evidence_says_who_wrote_the_probes(maker) -> None:
    """Plan 12 C4a: probes the QA role wrote carry their source into the evidence."""
    source = {"role": "qa", "request_id": "req-1", "agent_run_id": "run-1"}
    workspace, run, user_id = await _seed_with_criteria(
        maker, "testing", _criteria(probes_source=source)
    )
    try:
        await _orchestrator(maker, App()).drive(run.id)

        probes, pages = _observations(await _evidence(maker, run.id))
        assert probes[0].detail["probes_source"] == source
        assert "probes_source" not in pages[0].detail
    finally:
        await _cleanup(maker, workspace, user_id)


async def test_probes_a_person_gave_have_no_source(maker) -> None:
    workspace, run, user_id = await _seed_with_criteria(maker, "testing", _criteria())
    try:
        await _orchestrator(maker, App()).drive(run.id)

        probes, _ = _observations(await _evidence(maker, run.id))
        assert "probes_source" not in probes[0].detail
    finally:
        await _cleanup(maker, workspace, user_id)
