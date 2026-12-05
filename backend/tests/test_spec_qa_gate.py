# ruff: noqa: E501, F811  (db_session is an imported pytest fixture)
"""Plan 12 C4b: the QA gate between Spec Kit's ``tasks`` and ``implement``.

With ``workspaces.qa_before_implement`` on, approving ``tasks`` starts one ``qa`` run that
proposes API probes for the workflow; the owner approves them (edited or not) before
``implement`` may run, and they are the probes ``implement`` is verified with. With the option
off nothing changes. Nothing here imports the OpenHands SDK at module level (gotcha 14).
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import auth as auth_module
from app.api import specs as specs_module
from app.core.config import Settings
from app.main import app
from app.models import (
    AgentRun,
    AuditLog,
    CustomCommand,
    Notification,
    SpecPhase,
    SpecWorkflow,
    VerificationRun,
)
from app.schemas.specs import SpecWorkflowResponse
from app.services import spec_qa
from app.services.agents import AgentRunAlreadyActiveError, AgentService
from app.services.dashboard import SqlAlchemyDashboardService
from app.services.reconciliation import reconcile_interrupted_runs
from app.services.runtime import run_registry
from app.services.speckit import SpecGateError, SpecKitService
from app.services.verification import proposed_probes
from app.services.verification.orchestrator import PlanCriteria, VerificationOrchestrator
from app.services.verification.probes import Probe, probes_to_rows
from app.services.verification.proposed_probes import (
    ProposedProbesError,
    record_for_run,
    record_proposed_probes,
    record_workflow_probes,
)
from app.services.verification.spec_link import criteria_for_workflow
from app.services.workspaces import WorkspaceNotFoundError
from tests.sandbox.fakes import FakeSandboxRuntime
from tests.test_reconciliation import runtimes
from tests.test_specs import (
    FakeRuntime,
    db_session,  # noqa: F401
    make_user_workspace,
    make_workflow,
    override_get_current_user,
    speckit_override,
)

PROBES = (
    Probe(method="POST", path="/login", expect_status=200, body={"user": "ada"}),
    Probe(method="POST", path="/login", expect_status=422, body={}),
    Probe(method="GET", path="/me", expect_status=200, headers={"x-token": "s3cret"}),
)
READY = {"plan": "approved", "tasks": "approved"}


async def _world(session, *, option=True, phases=None, qa_status="none", qa_run=None, probes=None):
    """A workspace (option on by default), a workflow and, with ``qa_run``, its QA run."""
    user, workspace = await make_user_workspace(session, owner_email=f"qa-{uuid4()}@example.com")
    workspace.qa_before_implement = option
    workspace.sandbox_id = f"sandbox-{uuid4().hex[:8]}"  # unique: a test may build two worlds
    workflow = await make_workflow(session, workspace, user, phase_status=phases or READY)
    run = None
    if qa_run is not None:
        run = AgentRun(
            workspace_id=workspace.id,
            user_id=user.id,
            prompt="write probes",
            status=qa_run,
            provider="openhands",
            model="m",
            role="qa",
            working_dir=workflow.worktree_path,
        )
        session.add(run)
        await session.flush()
        workflow.qa_agent_run_id = run.id
    workflow.qa_status = qa_status
    workflow.qa_probes = probes_to_rows(probes) if probes else None
    await session.commit()
    return user, workspace, workflow, run


def _service(session, session_maker) -> SpecKitService:
    return SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())


def _capture_runs(monkeypatch, *, error: Exception | None = None) -> list[dict]:
    """Replace ``create_run``: records each call and inserts a ``thinking`` run row."""
    calls: list[dict] = []

    async def fake_create_run(self, workspace_id, user_id, prompt, working_dir=None, **kwargs):
        calls.append({"prompt": prompt, "working_dir": working_dir, **kwargs})
        if error is not None:
            raise error
        run = AgentRun(
            workspace_id=workspace_id,
            user_id=user_id,
            prompt=prompt,
            status="thinking",
            provider="openhands",
            model="m",
            role=kwargs.get("role", "developer"),
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(AgentService, "create_run", fake_create_run)
    monkeypatch.setattr(SpecKitService, "_finalize_phase", noop)
    return calls


async def _reload(session_maker, workflow_id) -> SpecWorkflow:
    async with session_maker() as session:
        return await session.get(SpecWorkflow, workflow_id)


# --- the gate ----------------------------------------------------------------------------


async def test_option_off_leaves_the_implement_gate_as_it_was(db_session):
    session, session_maker = db_session
    _user, _workspace, workflow, _ = await _world(session, option=False)

    await _service(session, session_maker)._assert_prerequisites(workflow.id, "implement")


async def test_option_on_blocks_implement_until_the_probes_are_approved(db_session):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="proposed", probes=PROBES)
    service = _service(session, session_maker)

    with pytest.raises(SpecGateError, match="QA"):
        await service.run_phase(workspace.id, workflow.id, "implement", user.id)

    workflow.qa_status = "approved"
    await session.commit()
    await service._assert_prerequisites(workflow.id, "implement")


@pytest.mark.parametrize("qa_status", ["none", "running"])
async def test_option_on_blocks_a_workflow_that_never_implemented(db_session, qa_status):
    session, session_maker = db_session
    _user, _workspace, workflow, _ = await _world(session, qa_status=qa_status)

    with pytest.raises(SpecGateError, match="QA"):
        await _service(session, session_maker)._assert_prerequisites(workflow.id, "implement")


async def test_a_workflow_that_already_implemented_is_not_blocked_retroactively(db_session):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="none")
    earlier = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="implement",
        status="completed",
        provider="mock",
        model="m",
    )
    session.add(earlier)
    await session.flush()
    implement = await session.scalar(
        select(SpecPhase).where(
            SpecPhase.workflow_id == workflow.id, SpecPhase.phase == "implement"
        )
    )
    implement.agent_run_id = earlier.id
    implement.status = "error"
    await session.commit()
    service = _service(session, session_maker)

    await service._assert_prerequisites(workflow.id, "implement")

    # A note means QA was asked for and has not delivered: that gates again.
    workflow.qa_note = spec_qa.REPLAN_NOTE
    await session.commit()
    with pytest.raises(SpecGateError, match="QA"):
        await service._assert_prerequisites(workflow.id, "implement")

    # Only ``none`` is waved through: probes a person has not decided on still gate.
    workflow.qa_note = None
    workflow.qa_status = "proposed"
    await session.commit()
    with pytest.raises(SpecGateError, match="QA"):
        await service._assert_prerequisites(workflow.id, "implement")


# --- the driver: approving ``tasks`` starts the QA run -------------------------------------


async def test_approving_tasks_starts_one_qa_run_in_the_feature_worktree(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, phases={"plan": "approved", "tasks": "awaiting_review"}
    )
    calls = _capture_runs(monkeypatch)
    release = asyncio.Event()

    async def blocking_finalize(*_args, **_kwargs):
        await release.wait()

    monkeypatch.setattr(spec_qa, "finalize_qa", blocking_finalize)

    phase = await _service(session, session_maker).approve_phase(
        workspace.id, workflow.id, "tasks", user.id
    )

    assert phase.status == "approved"
    [call] = calls
    assert call["role"] == "qa"
    assert call["started_by_system"] is True
    assert call["allow_requests"] is False
    assert call["working_dir"] == workflow.worktree_path
    assert workflow.spec_dir in call["prompt"]
    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "running"
    assert stored.qa_agent_run_id is not None
    # The finaliser is in the shared registry under a key that is neither a phase id nor a run.
    key = spec_qa.qa_finalizer_key(workflow.id)
    phase_ids = set(
        await session.scalars(select(SpecPhase.id).where(SpecPhase.workflow_id == workflow.id))
    )
    assert key not in phase_ids | {stored.qa_agent_run_id, workflow.id}
    task = run_registry.get_task(key)
    assert task is not None and not task.done()
    release.set()
    await task


async def test_approving_tasks_with_the_option_off_starts_nothing(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, option=False, phases={"plan": "approved", "tasks": "awaiting_review"}
    )
    calls = _capture_runs(monkeypatch)

    await _service(session, session_maker).approve_phase(workspace.id, workflow.id, "tasks", user.id)

    assert calls == []
    assert (await _reload(session_maker, workflow.id)).qa_status == "none"


async def test_a_refused_qa_run_never_fails_the_tasks_approval(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, phases={"plan": "approved", "tasks": "awaiting_review"}
    )
    _capture_runs(monkeypatch, error=AgentRunAlreadyActiveError())

    phase = await _service(session, session_maker).approve_phase(
        workspace.id, workflow.id, "tasks", user.id
    )

    assert phase.status == "approved"
    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "none"
    assert "active agent run" in stored.qa_note


# --- who writes ``qa_probes`` --------------------------------------------------------------


async def test_the_workflows_qa_run_stores_its_probes(db_session):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(session, qa_status="running", qa_run="executing")

    async with session_maker() as writer:
        assert await record_workflow_probes(writer, run_id=run.id, probes=PROBES) == 3

    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "proposed"
    assert stored.qa_probes == probes_to_rows(PROBES)
    audit = await session.scalar(
        select(AuditLog).where(
            AuditLog.action == "spec_qa_probes_proposed", AuditLog.target_id == str(workflow.id)
        )
    )
    assert audit.user_id == user.id and audit.workspace_id == workspace.id
    assert audit.log_metadata == {"agent_run_id": str(run.id), "count": 3}
    assert "s3cret" not in str(audit.log_metadata)


async def test_a_second_call_in_the_same_run_is_refused(db_session):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status="running", qa_run="executing")
    async with session_maker() as writer:
        await record_workflow_probes(writer, run_id=run.id, probes=PROBES)

    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError, match="already"):
            await record_workflow_probes(writer, run_id=run.id, probes=PROBES[:1])

    assert (await _reload(session_maker, workflow.id)).qa_probes == probes_to_rows(PROBES)


@pytest.mark.parametrize(
    ("qa_status", "run_status", "role"),
    [
        ("approved", "executing", "qa"),  # nothing is being asked of this run any more
        ("none", "executing", "qa"),  # reset by a re-plan while the run was still going
        ("running", "completed", "qa"),  # the run is over
        ("running", "executing", "developer"),  # no tool in the profile
    ],
)
async def test_only_the_active_qa_run_of_a_running_gate_writes(
    db_session, qa_status, run_status, role
):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status=qa_status, qa_run=run_status)
    run.role = role
    await session.commit()

    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError):
            await record_workflow_probes(writer, run_id=run.id, probes=PROBES)

    assert (await _reload(session_maker, workflow.id)).qa_probes is None


async def test_a_run_no_workflow_names_cannot_write_a_workflows_probes(db_session):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="running")
    stranger = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="p",
        status="executing",
        provider="openhands",
        model="m",
        role="qa",
        working_dir=workflow.worktree_path,
    )
    session.add(stranger)
    await session.commit()

    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError):
            await record_workflow_probes(writer, run_id=stranger.id, probes=PROBES)
    # ...and the dispatcher sends it to the conversation writer, which refuses it too.
    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError):
            await record_for_run(writer, run_id=stranger.id, probes=PROBES)

    assert (await _reload(session_maker, workflow.id)).qa_probes is None


async def test_the_dispatcher_picks_the_writer_from_the_rows(db_session):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status="running", qa_run="executing")

    async with session_maker() as writer:
        assert await record_for_run(writer, run_id=run.id, probes=PROBES) == (3, "workflow")

    assert (await _reload(session_maker, workflow.id)).qa_status == "proposed"
    # C4a's writer has no flag for a workflow: the same run cannot use it.
    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError):
            await record_proposed_probes(writer, run_id=run.id, probes=PROBES)


async def test_an_invalid_probe_stores_nothing(db_session):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status="running", qa_run="executing")
    bad = (*PROBES, Probe(method="GET", path="/../execd", expect_status=200))

    async with session_maker() as writer:
        with pytest.raises(ProposedProbesError, match="Probe 4"):
            await record_workflow_probes(writer, run_id=run.id, probes=bad)

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_probes) == ("running", None)


# --- the finaliser -------------------------------------------------------------------------


async def test_a_finished_run_with_probes_waits_for_a_person(db_session):
    session, session_maker = db_session
    user, _workspace, workflow, run = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )

    await spec_qa.finalize_qa(session_maker, workflow.id, run.id)

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_note) == ("proposed", None)
    note = await session.scalar(
        select(Notification).where(
            Notification.user_id == user.id, Notification.notification_type == "spec_qa_proposed"
        )
    )
    assert note is not None and "3" in note.message


@pytest.mark.parametrize(
    ("run_status", "expected"),
    [("completed", "no probes"), ("error", "error"), ("stopped", "stopped")],
)
async def test_a_failed_or_empty_run_returns_to_none_with_the_reason(
    db_session, run_status, expected
):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status="running", qa_run=run_status)

    await spec_qa.finalize_qa(session_maker, workflow.id, run.id)

    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "none"
    assert expected in stored.qa_note


async def test_a_finaliser_for_a_replaced_run_changes_nothing(db_session):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(session, qa_status="running", qa_run="executing")
    old = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="p",
        status="error",
        provider="openhands",
        model="m",
        role="qa",
    )
    session.add(old)
    await session.commit()

    await spec_qa.finalize_qa(session_maker, workflow.id, old.id)

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_agent_run_id) == ("running", run.id)


async def test_startup_returns_a_gate_whose_qa_run_died_to_none(db_session):
    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(session, qa_status="running", qa_run="thinking")
    agents, commands = runtimes()

    await reconcile_interrupted_runs(session_maker, agent_runtime=agents, command_runtime=commands)

    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "none"
    assert "restart" in stored.qa_note
    assert (await session.get(AgentRun, run.id, populate_existing=True)).status == "error"


# --- approve and retry ---------------------------------------------------------------------


async def test_the_owner_approves_the_proposed_probes(db_session):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )

    result = await _service(session, session_maker).approve_qa(workspace.id, workflow.id, user.id)

    assert result.qa_status == "approved"
    assert result.qa_probes == probes_to_rows(PROBES)
    audit = await session.scalar(
        select(AuditLog).where(
            AuditLog.action == "spec_qa_probes_approved", AuditLog.target_id == str(workflow.id)
        )
    )
    assert audit.log_metadata == {"count": 3, "edited": False, "agent_run_id": str(run.id)}


async def test_the_owner_may_edit_the_list_before_approving(db_session):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )
    edited = [
        # The third stored probe, its path changed; the header value comes back masked.
        {
            "index": 2,
            "method": "GET",
            "path": "/profile",
            "expect_status": 200,
            "headers": {"x-token": "***"},
        },
        {"method": "DELETE", "path": "/login", "expect_status": 204},
    ]

    result = await _service(session, session_maker).approve_qa(
        workspace.id, workflow.id, user.id, edited
    )

    assert result.qa_status == "approved"
    assert [(p["method"], p["path"]) for p in result.qa_probes] == [
        ("GET", "/profile"),
        ("DELETE", "/login"),
    ]
    assert result.qa_probes[0]["headers"] == {"x-token": "s3cret"}


@pytest.mark.parametrize(
    "edited",
    [
        [{"method": "GET", "path": "/me", "expect_status": 200, "headers": {"x-token": "***"}}],
        [{"index": 0, "method": "GET", "path": "/me", "expect_status": 200, "headers": {"a": "***"}}],
        [{"index": 9, "method": "GET", "path": "/me", "expect_status": 200}],
    ],
)
async def test_a_masked_header_without_a_stored_value_is_refused(db_session, edited):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )

    with pytest.raises(spec_qa.InvalidQaProbesError):
        await _service(session, session_maker).approve_qa(workspace.id, workflow.id, user.id, edited)

    assert (await _reload(session_maker, workflow.id)).qa_status == "proposed"


@pytest.mark.parametrize("qa_status", ["none", "running", "approved"])
async def test_only_proposed_probes_can_be_approved(db_session, qa_status):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status=qa_status)

    with pytest.raises(spec_qa.SpecQaNotProposedError):
        await _service(session, session_maker).approve_qa(workspace.id, workflow.id, user.id)


async def test_only_the_owner_approves_or_retries(db_session, monkeypatch):
    session, session_maker = db_session
    _user, workspace, workflow, _ = await _world(session, qa_status="proposed", probes=PROBES)
    other, _, _, _ = await _world(session)
    await session.commit()
    calls = _capture_runs(monkeypatch)
    service = _service(session, session_maker)

    with pytest.raises(WorkspaceNotFoundError):
        await service.approve_qa(workspace.id, workflow.id, other.id)
    with pytest.raises(WorkspaceNotFoundError):
        await service.retry_qa(workspace.id, workflow.id, other.id)

    assert calls == []
    assert (await _reload(session_maker, workflow.id)).qa_status == "proposed"


@pytest.mark.parametrize("qa_status", ["none", "proposed", "approved"])
async def test_retry_starts_a_new_qa_run_and_drops_the_old_list(db_session, monkeypatch, qa_status):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, qa_status=qa_status, probes=PROBES if qa_status != "none" else None
    )
    workflow.qa_note = "The QA run proposed no probes."
    await session.commit()
    calls = _capture_runs(monkeypatch)
    monkeypatch.setattr(spec_qa, "finalize_qa", lambda *a, **k: asyncio.sleep(0))

    result = await _service(session, session_maker).retry_qa(workspace.id, workflow.id, user.id)

    assert [call["role"] for call in calls] == ["qa"]
    assert (result.qa_status, result.qa_probes, result.qa_note) == ("running", None, None)


async def _mark_implemented(session, user, workspace, workflow) -> None:
    earlier = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="implement",
        status="completed",
        provider="mock",
        model="m",
    )
    session.add(earlier)
    await session.flush()
    implement = await session.scalar(
        select(SpecPhase).where(
            SpecPhase.workflow_id == workflow.id, SpecPhase.phase == "implement"
        )
    )
    implement.agent_run_id = earlier.id
    await session.commit()


async def test_retry_keeps_approved_probes_that_implement_already_ran_with(
    db_session, monkeypatch
):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="approved", probes=PROBES)
    await _mark_implemented(session, user, workspace, workflow)
    calls = _capture_runs(monkeypatch)

    with pytest.raises(spec_qa.SpecQaImplementedError):
        await _service(session, session_maker).retry_qa(workspace.id, workflow.id, user.id)

    stored = await _reload(session_maker, workflow.id)
    assert calls == []
    assert (stored.qa_status, stored.qa_probes) == ("approved", probes_to_rows(PROBES))


async def test_approval_names_the_list_the_person_saw(db_session):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )
    service = _service(session, session_maker)

    with pytest.raises(spec_qa.SpecQaStaleError):
        await service.approve_qa(workspace.id, workflow.id, user.id, agent_run_id=uuid4())
    assert (await _reload(session_maker, workflow.id)).qa_status == "proposed"

    result = await service.approve_qa(workspace.id, workflow.id, user.id, agent_run_id=run.id)
    assert result.qa_status == "approved"


async def test_approving_stops_a_qa_run_still_going(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(
        session, qa_status="proposed", qa_run="executing", probes=PROBES
    )
    stopped: list = []

    async def fake_stop(self, run_id):
        stopped.append(run_id)
        raise RuntimeError("the stop failed")  # best effort: never fails the approval

    monkeypatch.setattr(AgentService, "stop_active_run", fake_stop)

    result = await _service(session, session_maker).approve_qa(workspace.id, workflow.id, user.id)

    assert stopped == [run.id]
    assert result.qa_status == "approved"


async def test_a_run_that_changed_files_is_reported_on_the_card(db_session):
    from app.models import AgentFileChange

    session, session_maker = db_session
    _user, _workspace, workflow, run = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )
    session.add(
        AgentFileChange(agent_run_id=run.id, path="specs/001-x/tasks.md", status="modified")
    )
    await session.commit()

    await spec_qa.finalize_qa(session_maker, workflow.id, run.id, poll_seconds=0)

    stored = await _reload(session_maker, workflow.id)
    assert stored.qa_status == "proposed"
    assert "changed 1 files" in stored.qa_note


async def test_retry_is_refused_while_a_qa_run_is_going_or_tasks_is_not_approved(
    db_session, monkeypatch
):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="running", qa_run="executing")
    calls = _capture_runs(monkeypatch)
    service = _service(session, session_maker)

    with pytest.raises(spec_qa.SpecQaRunningError):
        await service.retry_qa(workspace.id, workflow.id, user.id)

    user, workspace, workflow, _ = await _world(
        session, phases={"plan": "approved", "tasks": "awaiting_review"}
    )
    with pytest.raises(SpecGateError):
        await service.retry_qa(workspace.id, workflow.id, user.id)
    assert calls == []


async def test_a_refused_retry_reaches_the_caller(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session)
    _capture_runs(monkeypatch, error=AgentRunAlreadyActiveError())

    with pytest.raises(AgentRunAlreadyActiveError):
        await _service(session, session_maker).retry_qa(workspace.id, workflow.id, user.id)

    assert (await _reload(session_maker, workflow.id)).qa_status == "none"


# --- the routes ----------------------------------------------------------------------------


async def test_the_qa_routes_approve_and_never_return_a_header_value(db_session):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session, qa_status="proposed", qa_run="completed", probes=PROBES
    )
    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(user)
    app.dependency_overrides[specs_module.get_speckit_service] = speckit_override(
        session, session_maker, FakeRuntime()
    )
    base = f"/workspaces/{workspace.id}/spec/workflows/{workflow.id}"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            shown = await client.get(base)
            bad = await client.post(
                f"{base}/qa/approve",
                json={"probes": [{"method": "GET", "path": "/../x", "expect_status": 200}]},
            )
            empty = await client.post(f"{base}/qa/approve", json={"probes": []})
            approved = await client.post(f"{base}/qa/approve", json={})
            again = await client.post(f"{base}/qa/approve", json={})
    finally:
        app.dependency_overrides.clear()

    assert shown.status_code == 200
    assert shown.json()["qa_status"] == "proposed"
    assert shown.json()["qa_probes"][2]["headers"] == {"x-token": "***"}
    assert "s3cret" not in shown.text
    assert bad.status_code == 422
    assert empty.status_code == 422
    assert approved.status_code == 200
    assert approved.json()["qa_status"] == "approved"
    assert "s3cret" not in approved.text
    assert again.status_code == 409


async def test_the_retry_route_maps_refusals(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="running", qa_run="executing")
    _capture_runs(monkeypatch)
    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(user)
    app.dependency_overrides[specs_module.get_speckit_service] = speckit_override(
        session, session_maker, FakeRuntime()
    )
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                f"/workspaces/{workspace.id}/spec/workflows/{workflow.id}/qa/retry"
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409


def test_the_response_masks_headers_of_stored_probes():
    assert "qa_probes" in SpecWorkflowResponse.model_fields
    masked = SpecWorkflowResponse._hide_qa_probe_headers(probes_to_rows(PROBES))
    assert masked[2]["headers"] == {"x-token": "***"}
    assert masked[0] == probes_to_rows(PROBES)[0]


# --- criteria ------------------------------------------------------------------------------


async def _test_command(session, workspace) -> None:
    session.add(
        CustomCommand(workspace_id=workspace.id, name="Test", command="pytest -q", role="test")
    )
    await session.commit()


async def test_approved_probes_replace_the_workflows_own(db_session):
    session, _ = db_session
    user, workspace, workflow, run = await _world(
        session, qa_status="approved", qa_run="completed", probes=PROBES
    )
    workflow.verification = {
        "test_command": "make test",
        "probes": [{"method": "GET", "path": "/old", "expect_status": 200}],
    }
    await session.commit()

    criteria = await criteria_for_workflow(session, workspace, workflow)

    assert criteria.test_command == "make test"
    assert criteria.probes == PROBES
    assert criteria.probes_source == {"role": "qa", "agent_run_id": str(run.id)}


async def test_approved_probes_join_the_derived_test_command(db_session):
    session, _ = db_session
    user, workspace, workflow, _ = await _world(
        session, qa_status="approved", qa_run="completed", probes=PROBES
    )
    await _test_command(session, workspace)

    criteria = await criteria_for_workflow(session, workspace, workflow)

    assert criteria.test_command == "pytest -q"
    assert criteria.probes == PROBES
    assert criteria.probes_source["role"] == "qa"


async def test_approved_probes_alone_are_criteria(db_session):
    session, _ = db_session
    _user, workspace, workflow, _ = await _world(
        session, qa_status="approved", qa_run="completed", probes=PROBES
    )

    criteria = await criteria_for_workflow(session, workspace, workflow)

    assert criteria is not None
    assert criteria.test_command == ""
    assert criteria.probes == PROBES
    assert criteria.cwd == workflow.worktree_path


@pytest.mark.parametrize("qa_status", ["none", "running", "proposed"])
async def test_probes_nobody_approved_are_never_used(db_session, qa_status):
    session, _ = db_session
    user, workspace, workflow, _ = await _world(session, qa_status=qa_status, probes=PROBES)

    assert await criteria_for_workflow(session, workspace, workflow) is None

    await _test_command(session, workspace)
    criteria = await criteria_for_workflow(session, workspace, workflow)
    assert criteria.probes == () and criteria.probes_source is None


async def test_a_stored_probe_that_no_longer_validates_is_dropped(db_session):
    session, _ = db_session
    _user, workspace, workflow, _ = await _world(
        session, qa_status="approved", qa_run="completed", probes=PROBES[:1]
    )
    workflow.qa_probes = [
        *workflow.qa_probes,
        {"method": "GET", "path": "/../execd", "expect_status": 200},
    ]
    await session.commit()

    assert proposed_probes.approved_workflow_probes(workflow).probes == PROBES[:1]
    assert (await criteria_for_workflow(session, workspace, workflow)).probes == PROBES[:1]


async def test_a_run_without_a_test_command_records_no_test_evidence(db_session):
    """Probes-only criteria: nothing is run for the test step, so nothing is claimed."""
    session, session_maker = db_session
    user, workspace, _workflow, _ = await _world(session)
    run = VerificationRun(
        workspace_id=workspace.id,
        plan_ref="specs/001-add-auth/plan.md",
        status="testing",
        criteria={"test_command": "", "max_iterations": 2},
        created_by=user.id,
    )
    session.add(run)
    await session.commit()
    runtime = FakeSandboxRuntime()
    orchestrator = VerificationOrchestrator(
        PlanCriteria("ignored"), session_maker=session_maker, runtime=runtime
    )

    final = await orchestrator.drive(run.id)

    assert final.status == "review"
    assert runtime.exec_calls == []


# --- re-planning ---------------------------------------------------------------------------


@pytest.mark.parametrize("phase_name", ["specify", "plan", "tasks"])
async def test_requesting_changes_on_plan_or_tasks_resets_the_gate(
    db_session, monkeypatch, phase_name
):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session,
        phases={"specify": "approved", "plan": "approved", "tasks": "approved"}
        | {phase_name: "awaiting_review"},
        qa_status="approved",
        qa_run="completed",
        probes=PROBES,
    )
    _capture_runs(monkeypatch)

    await _service(session, session_maker).request_changes(
        workspace.id, workflow.id, phase_name, user.id, "cover logout too"
    )

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_probes, stored.qa_agent_run_id) == ("none", None, None)
    assert stored.qa_note is None


async def test_replanning_after_implement_gates_implement_again(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session,
        phases={"specify": "approved", "plan": "awaiting_review", "tasks": "approved"},
        qa_status="approved",
        probes=PROBES,
    )
    await _mark_implemented(session, user, workspace, workflow)
    _capture_runs(monkeypatch)
    service = _service(session, session_maker)

    await service.request_changes(workspace.id, workflow.id, "plan", user.id, "use sessions")

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_note) == ("none", spec_qa.REPLAN_NOTE)
    plan = await session.scalar(
        select(SpecPhase).where(SpecPhase.workflow_id == workflow.id, SpecPhase.phase == "plan")
    )
    plan.status = "approved"
    await session.commit()
    with pytest.raises(SpecGateError, match="QA"):
        await service._assert_prerequisites(workflow.id, "implement")


async def test_rerunning_another_phase_keeps_the_gate(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, _ = await _world(
        session,
        phases={"specify": "approved", "plan": "approved", "tasks": "approved"},
        qa_status="approved",
        probes=PROBES,
    )
    _capture_runs(monkeypatch)

    await _service(session, session_maker).run_phase(workspace.id, workflow.id, "implement", user.id)

    stored = await _reload(session_maker, workflow.id)
    assert (stored.qa_status, stored.qa_probes) == ("approved", probes_to_rows(PROBES))


async def test_replanning_stops_a_qa_run_still_going(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace, workflow, run = await _world(
        session,
        phases={"specify": "approved", "plan": "approved", "tasks": "approved"},
        qa_status="running",
        qa_run="executing",
    )
    _capture_runs(monkeypatch)
    stopped: list = []

    async def fake_stop(self, run_id):
        stopped.append(run_id)
        run.status = "stopped"  # the real one ends the run, which frees the workspace's slot
        await self.session.flush()
        return True

    monkeypatch.setattr(AgentService, "stop_active_run", fake_stop)

    await _service(session, session_maker).run_phase(workspace.id, workflow.id, "plan", user.id)

    assert stopped == [run.id]
    assert (await _reload(session_maker, workflow.id)).qa_status == "none"


# --- the review queue and the option -------------------------------------------------------


async def test_proposed_probes_are_in_the_owners_review_queue(db_session):
    session, _ = db_session
    user, workspace, workflow, _ = await _world(session, qa_status="proposed", probes=PROBES)
    other, _, _, _ = await _world(session)
    _, _, quiet, _ = await _world(session, qa_status="approved", probes=PROBES)
    await session.commit()
    service = SqlAlchemyDashboardService(session)

    items = [item for item in await service.review_queue(user.id) if item.type == "spec_qa"]

    assert [(item.id, item.workspace_id, item.spec_workflow_id) for item in items] == [
        (workflow.id, workspace.id, workflow.id)
    ]
    assert items[0].title == workflow.feature_name
    assert [i for i in await service.review_queue(other.id) if i.type == "spec_qa"] == []


async def test_the_owner_turns_the_option_on_and_off(db_session):
    from app.schemas.workspaces import WorkspaceResponse, WorkspaceUpdateRequest
    from app.services.workspaces import SqlAlchemyWorkspaceService, WorkspaceSecretCipher

    session, _ = db_session
    user, workspace, _workflow, _ = await _world(session, option=False)
    service = SqlAlchemyWorkspaceService(
        session=session,
        cipher=WorkspaceSecretCipher(Settings().workspace_env_encryption_key),
        runtime=object(),  # type: ignore[arg-type]  (update never touches the sandbox)
    )

    assert (await service.update(workspace.id, user.id, qa_before_implement=True)).qa_before_implement
    # Only the owner flips it: a team lead reaches ``update`` but may not change the gate.
    from app.services.workspaces import WorkspaceAccessDeniedError

    lead_id = uuid4()

    async def as_manager(_workspace_id, _user_id):
        return workspace

    service.get_for_manager = as_manager  # type: ignore[method-assign]
    with pytest.raises(WorkspaceAccessDeniedError):
        await service.update(workspace.id, lead_id, qa_before_implement=False)
    assert (await service.update(workspace.id, lead_id, qa_before_implement=True)).qa_before_implement
    assert (await service.update(workspace.id, user.id, name="Renamed")).qa_before_implement
    off = await service.update(workspace.id, user.id, qa_before_implement=False)
    assert off.qa_before_implement is False
    assert "qa_before_implement" in WorkspaceResponse.model_fields
    assert WorkspaceUpdateRequest(qa_before_implement=True).qa_before_implement is True
