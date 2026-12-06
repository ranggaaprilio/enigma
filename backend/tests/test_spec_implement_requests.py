# ruff: noqa: E501
"""Plan 12 C8: the Spec Kit ``implement`` run can ask another role.

The run gets a conversation of its own; a completion that only left a request is not the phase's
completion: the phase follows the conversation to the run that continues it, and is finalised
(and verified) once, at the real end.
"""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import auth as auth_module
from app.api import specs as specs_module
from app.core.config import Settings
from app.main import app
from app.models import (
    AgentRequest,
    AgentRun,
    AgentSession,
    Notification,
    SpecPhase,
    SpecWorkflow,
    WorkspaceWorktree,
)
from app.services import agent_requests, speckit
from app.services.agents import AgentService, AgentSessionReadOnlyError
from app.services.reconciliation import reconcile_interrupted_runs
from app.services.speckit import SpecKitService, SpecPhaseNotRunningError
from tests.test_specs import (
    FakeRuntime,
    _capture_verification_starts,
    make_user_workspace,
    make_workflow,
    override_get_current_user,
    speckit_override,
)
from tests.test_specs import db_session as _shared_db_session

db_session = _shared_db_session  # the shared rolled-back fixture

CRITERIA = {"test_command": "pytest -q", "observe_port": None, "max_iterations": 2}


def _run(workspace, user, *, status="completed", session_id=None, role="developer", tokens=None, cost=None):
    return AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        session_id=session_id,
        prompt="implement",
        status=status,
        provider="mock",
        model="mock-agent",
        role=role,
        tokens_used=tokens,
        estimated_cost=cost,
        completed_at=datetime.now(UTC) if status in {"completed", "error", "stopped"} else None,
    )


async def _implement_in_conversation(session, user, workspace, *, verification=CRITERIA):
    """A running implement phase whose first run completed after asking for help."""
    workflow = await make_workflow(
        session,
        workspace,
        user,
        phase_status={"plan": "approved", "tasks": "approved", "implement": "running"},
    )
    workflow.verification = verification
    conversation = AgentSession(workspace_id=workspace.id, user_id=user.id, title="implement")
    session.add(conversation)
    await session.flush()
    asker = _run(workspace, user, session_id=conversation.id)
    session.add(asker)
    await session.flush()
    phase = await _phase(session, workflow.id)
    phase.session_id = conversation.id
    phase.agent_run_id = asker.id
    await session.commit()
    return workflow, conversation, asker


async def _phase(session, workflow_id, name="implement") -> SpecPhase:
    return (
        await session.execute(
            select(SpecPhase).where(SpecPhase.workflow_id == workflow_id, SpecPhase.phase == name)
        )
    ).scalar_one()


async def _request(session, workspace, conversation, asker, **values) -> AgentRequest:
    request = AgentRequest(
        workspace_id=workspace.id,
        session_id=conversation.id,
        from_run_id=asker.id,
        from_role="developer",
        to_role=values.pop("to_role", "devops"),
        need="Redis on 6379",
        **values,
    )
    session.add(request)
    await session.commit()
    return request


async def _state(session_maker, workflow_id):
    async with session_maker() as s:
        phase = await _phase(s, workflow_id)
        workflow = await s.get(SpecWorkflow, workflow_id)
        return phase.status, workflow.status, phase.agent_run_id


@pytest.fixture
def fast_poll(monkeypatch):
    monkeypatch.setattr(speckit, "PHASE_POLL_INTERVAL_SECONDS", 0.01)


# --- run_phase: implement runs in a conversation, other phases do not ---------------------------


def _capture_create_run(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_create_run(self, workspace_id, user_id, prompt, working_dir=None, **kwargs):
        calls.append({"working_dir": working_dir, **kwargs})
        run = AgentRun(
            workspace_id=workspace_id,
            user_id=user_id,
            session_id=kwargs.get("session_id"),
            prompt=prompt,
            status="thinking",
            provider="mock",
            model="mock-agent",
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def noop_finalize(self, *args, **kwargs):
        return None

    monkeypatch.setattr(AgentService, "create_run", fake_create_run)
    monkeypatch.setattr(SpecKitService, "_finalize_phase", noop_finalize)
    return calls


async def test_implement_runs_in_a_new_conversation_on_the_feature_worktree(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8a-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user, phase_status={"plan": "approved", "tasks": "approved"})
    tree = WorkspaceWorktree(
        workspace_id=workspace.id, branch="001-add-auth", path="worktrees/001-add-auth", base_ref="main"
    )
    session.add(tree)
    await session.commit()
    calls = _capture_create_run(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    phase = await service.run_phase(workspace.id, workflow.id, "implement", user.id)

    [call] = calls
    assert call["working_dir"] == "worktrees/001-add-auth"
    assert call["worktree_id"] == tree.id
    assert call["allow_requests"] is True
    assert call["session_id"] is not None
    assert phase.session_id == call["session_id"]
    conversation = await session.get(AgentSession, phase.session_id)
    assert conversation.workspace_id == workspace.id
    assert conversation.user_id == user.id
    assert "implement" in conversation.title


async def test_implement_without_a_worktree_row_keeps_worktree_id_empty(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8b-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user, phase_status={"plan": "approved", "tasks": "approved"})
    await session.commit()
    calls = _capture_create_run(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service.run_phase(workspace.id, workflow.id, "implement", user.id)

    assert calls[0]["worktree_id"] is None
    assert calls[0]["session_id"] is not None


async def test_rerunning_implement_starts_a_fresh_conversation(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8c-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user, phase_status={"plan": "approved", "tasks": "approved"})
    await session.commit()
    calls = _capture_create_run(monkeypatch)
    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())

    await service.run_phase(workspace.id, workflow.id, "implement", user.id)
    async with session_maker() as s:
        run = await s.get(AgentRun, (await _phase(s, workflow.id)).agent_run_id)
        run.status = "completed"
        await s.commit()
    await service.run_phase(workspace.id, workflow.id, "implement", user.id)

    assert calls[0]["session_id"] != calls[1]["session_id"]


async def test_other_phases_still_run_without_a_conversation(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8d-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user, phase_status={"specify": "approved"})
    await session.commit()
    calls = _capture_create_run(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    phase = await service.run_phase(workspace.id, workflow.id, "plan", user.id)

    assert calls[0].get("session_id") is None
    assert calls[0].get("allow_requests", False) is False
    assert calls[0].get("worktree_id") is None
    assert phase.session_id is None


# --- the finaliser follows the conversation ---------------------------------------------------


async def test_a_completion_that_left_a_request_is_not_the_phase_completion(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8e-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    request = await _request(session, workspace, conversation, asker, status="running")
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    finaliser = asyncio.create_task(service._finalize_phase(workflow.id, "implement", asker.id, user.id))
    await asyncio.sleep(0.1)

    # Waiting for the answer: still running, nothing verified.
    assert not finaliser.done()
    assert await _state(session_maker, workflow.id) == ("running", "running", asker.id)
    assert started == []

    # C3 continues the conversation; the phase follows it to that run.
    async with session_maker() as s:
        answer = _run(workspace, user, status="executing", session_id=conversation.id)
        s.add(answer)
        await s.flush()
        row = await s.get(AgentRequest, request.id)
        row.status, row.result = "fulfilled", "redis listened on 6379"
        row.answered_at, row.answer_run_id = datetime.now(UTC), answer.id
        await s.commit()
    await asyncio.sleep(0.1)
    assert await _state(session_maker, workflow.id) == ("running", "running", answer.id)
    assert started == []

    async with session_maker() as s:
        (await s.get(AgentRun, answer.id)).status = "completed"
        await s.commit()
    await asyncio.wait_for(finaliser, 5)

    assert await _state(session_maker, workflow.id) == ("awaiting_review", "awaiting_review", answer.id)
    assert len(started) == 1


async def test_an_architect_answer_is_followed_the_same_way(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8f-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    answer = _run(workspace, user, session_id=conversation.id)
    session.add(answer)
    await session.flush()
    await _request(
        session,
        workspace,
        conversation,
        asker,
        to_role="architect",
        status="fulfilled",
        result="Trim the name.",
        answered_at=datetime.now(UTC),
        answer_run_id=answer.id,
    )
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert await _state(session_maker, workflow.id) == ("awaiting_review", "awaiting_review", answer.id)
    assert len(started) == 1


@pytest.mark.parametrize("request_status", ["failed", "refused"])
async def test_a_failed_or_refused_request_still_continues_to_a_real_end(db_session, monkeypatch, fast_poll, request_status):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8g-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace, verification=None)
    answer = _run(workspace, user, session_id=conversation.id)
    session.add(answer)
    await session.flush()
    await _request(
        session, workspace, conversation, asker,
        status=request_status, result="no", answered_at=datetime.now(UTC), answer_run_id=answer.id,
    )

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert await _state(session_maker, workflow.id) == ("completed", "completed", answer.id)


async def test_a_continuation_that_asks_again_is_followed_twice(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8h-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    second = _run(workspace, user, session_id=conversation.id)
    third = _run(workspace, user, session_id=conversation.id)
    session.add_all([second, third])
    await session.flush()
    now = datetime.now(UTC)
    await _request(session, workspace, conversation, asker, status="fulfilled", result="ok", answered_at=now, answer_run_id=second.id)
    await _request(session, workspace, conversation, second, to_role="qa", status="fulfilled", result="ok", answered_at=now, answer_run_id=third.id)
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert await _state(session_maker, workflow.id) == ("awaiting_review", "awaiting_review", third.id)
    assert len(started) == 1


async def test_an_answer_that_could_not_be_delivered_ends_the_phase_in_error(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8i-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    # Budget refused the continuation: answered, with no run to carry it.
    await _request(session, workspace, conversation, asker, status="fulfilled", result="ok", answered_at=datetime.now(UTC))
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert (await _state(session_maker, workflow.id))[:2] == ("error", "error")
    assert started == []
    async with session_maker() as s:
        note = (
            await s.execute(
                select(Notification)
                .where(Notification.user_id == user.id, Notification.notification_type == "spec_phase_error")
            )
        ).scalars().one()
    assert "devops" in note.message
    assert "Redis" not in note.message  # the need is agent text: never in a notification


async def test_a_completion_without_a_request_finalises_as_before(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8j-{uuid4()}@example.com")
    workflow, _conversation, asker = await _implement_in_conversation(session, user, workspace)
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert await _state(session_maker, workflow.id) == ("awaiting_review", "awaiting_review", asker.id)
    assert len(started) == 1


# --- stop -----------------------------------------------------------------------------------


def _capture_stops(monkeypatch) -> list:
    stopped: list = []

    async def fake_stop(self, run_id):
        stopped.append(run_id)
        return True

    monkeypatch.setattr(AgentService, "stop_active_run", fake_stop)
    return stopped


async def test_stopping_the_phase_ends_its_request_and_stops_the_handler(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8k-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    handler = _run(workspace, user, status="executing", role="devops")
    session.add(handler)
    await session.flush()
    request = await _request(session, workspace, conversation, asker, status="running", handler_run_id=handler.id)
    stopped = _capture_stops(monkeypatch)
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    finaliser = asyncio.create_task(service._finalize_phase(workflow.id, "implement", asker.id, user.id))
    await asyncio.sleep(0.05)
    await service.stop_phase(workspace.id, workflow.id, "implement", user.id)
    await asyncio.wait_for(finaliser, 5)

    assert set(stopped) == {handler.id, asker.id}
    async with session_maker() as s:
        row = await s.get(AgentRequest, request.id)
        assert row.status == "failed"
        assert row.answered_at is not None
        assert row.answer_run_id is None
    assert (await _state(session_maker, workflow.id))[:2] == ("error", "error")
    assert started == []


async def test_stopping_a_phase_that_is_not_running_is_refused(db_session, monkeypatch):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8l-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user, phase_status={"implement": "pending"})
    await session.commit()

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    with pytest.raises(SpecPhaseNotRunningError):
        await service.stop_phase(workspace.id, workflow.id, "implement", user.id)


async def test_the_stop_route_answers_409_when_nothing_runs(db_session):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8m-{uuid4()}@example.com")
    workflow = await make_workflow(session, workspace, user)
    await session.commit()

    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(user)
    app.dependency_overrides[specs_module.get_speckit_service] = speckit_override(session, session_maker, FakeRuntime())
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                f"/workspaces/{workspace.id}/spec/workflows/{workflow.id}/phases/implement/stop"
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409


# --- restart --------------------------------------------------------------------------------


async def test_a_restart_mid_request_ends_the_phase_and_never_answers(db_session):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8n-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    handler = _run(workspace, user, status="executing", role="devops")
    session.add(handler)
    await session.flush()
    request = await _request(session, workspace, conversation, asker, status="running", handler_run_id=handler.id)
    phase_id = (await _phase(session, workflow.id)).id

    await reconcile_interrupted_runs(session_maker, run_ids=[handler.id, phase_id])

    async with session_maker() as s:
        assert (await s.get(AgentRun, handler.id)).status == "error"
        row = await s.get(AgentRequest, request.id)
        assert row.status == "failed"
        assert row.answered_at is not None  # resume_open_requests leaves it alone
        assert row.answer_run_id is None
    assert (await _state(session_maker, workflow.id))[:2] == ("error", "error")


async def test_close_session_requests_also_closes_an_ended_unanswered_request(db_session):
    session, _ = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8o-{uuid4()}@example.com")
    _workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    request = await _request(session, workspace, conversation, asker, status="fulfilled", result="redis is up")

    handlers = await agent_requests.close_session_requests(session, conversation.id, "stopped")
    await session.commit()

    assert handlers == []
    await session.refresh(request)
    assert request.status == "fulfilled"  # its outcome stays
    assert request.result == "redis is up"
    assert request.answered_at is not None


# --- totals ---------------------------------------------------------------------------------


async def test_phase_totals_include_every_run_of_the_conversation(db_session):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8p-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    asker.tokens_used, asker.estimated_cost = 100, Decimal("0.01")
    handler = _run(workspace, user, role="devops", tokens=40, cost=Decimal("0.004"))
    answer = _run(workspace, user, session_id=conversation.id, tokens=60, cost=Decimal("0.006"))
    session.add_all([asker, handler, answer])
    await session.flush()
    await _request(session, workspace, conversation, asker, status="fulfilled", result="ok", handler_run_id=handler.id, answered_at=datetime.now(UTC), answer_run_id=answer.id)
    plan_run = _run(workspace, user, tokens=7, cost=Decimal("0.0007"))
    session.add(plan_run)
    await session.flush()
    (await _phase(session, workflow.id, "plan")).agent_run_id = plan_run.id
    await session.commit()

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    loaded = await service.get_workflow(workspace.id, workflow.id, user.id)
    by_name = {p.phase: p for p in loaded.phases}

    assert by_name["implement"].tokens_used == 200
    assert by_name["implement"].estimated_cost == pytest.approx(0.02)
    assert by_name["plan"].tokens_used == 7
    assert by_name["specify"].tokens_used is None

    from app.schemas.specs import SpecWorkflowResponse

    body = SpecWorkflowResponse.model_validate(loaded).model_dump()
    implement = next(p for p in body["phases"] if p["phase"] == "implement")
    assert implement["session_id"] == conversation.id
    assert implement["tokens_used"] == 200


# --- the phase owns its conversation ----------------------------------------------------------


async def test_a_phase_conversation_is_not_auto_verified(db_session, monkeypatch):
    from app.services.verification import agent_link

    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8q-{uuid4()}@example.com")
    workspace.auto_verify_agent_runs = True
    _workflow, conversation, _asker = await _implement_in_conversation(session, user, workspace)
    # The continuation, before the finaliser moved the phase to it.
    answer = _run(workspace, user, session_id=conversation.id)
    session.add(answer)
    await session.commit()

    async def must_not_be_reached(*args, **kwargs):
        raise AssertionError("a phase conversation's run must be skipped before this")

    monkeypatch.setattr(agent_link, "verifiable_agent_run", must_not_be_reached)
    assert await agent_link.auto_verify_agent_run(session_maker, Settings(), answer.id) is None


async def test_a_person_cannot_add_a_turn_to_a_phase_conversation(db_session):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8r-{uuid4()}@example.com")
    _workflow, conversation, _asker = await _implement_in_conversation(session, user, workspace)

    service = AgentService(session=session, session_maker=session_maker, settings=Settings())
    with pytest.raises(AgentSessionReadOnlyError):
        await service.append_turn(workspace.id, conversation.id, user.id, "hello")


async def test_a_phase_conversation_cannot_be_archived_or_deleted(db_session):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8s-{uuid4()}@example.com")
    _workflow, conversation, _asker = await _implement_in_conversation(session, user, workspace)

    service = AgentService(session=session, session_maker=session_maker, settings=Settings())
    with pytest.raises(AgentSessionReadOnlyError):
        await service.update_session(workspace.id, conversation.id, user.id, status="archived")
    with pytest.raises(AgentSessionReadOnlyError):
        await service.delete_session(workspace.id, conversation.id, user.id)
    assert (await session.get(AgentSession, conversation.id)).status == "active"


async def test_a_stop_between_the_answer_and_the_move_is_not_lost(db_session, monkeypatch, fast_poll):
    session, session_maker = db_session
    user, workspace = await make_user_workspace(session, owner_email=f"c8t-{uuid4()}@example.com")
    workflow, conversation, asker = await _implement_in_conversation(session, user, workspace)
    # The orchestrator already answered: the continuation runs, the phase still names the asker.
    answer = _run(workspace, user, status="executing", session_id=conversation.id)
    session.add(answer)
    await session.flush()
    await _request(session, workspace, conversation, asker, status="fulfilled", result="ok", answered_at=datetime.now(UTC), answer_run_id=answer.id)
    stopped = _capture_stops(monkeypatch)
    started = _capture_verification_starts(monkeypatch)

    service = SpecKitService(session, session_maker, Settings(), runtime=FakeRuntime())
    await service.stop_phase(workspace.id, workflow.id, "implement", user.id)
    assert answer.id in stopped

    # The finaliser wakes up afterwards (the fake stop left the run active; make it end).
    async with session_maker() as s:
        (await s.get(AgentRun, answer.id)).status = "stopped"
        await s.commit()
    await service._finalize_phase(workflow.id, "implement", asker.id, user.id)

    assert await _state(session_maker, workflow.id) == ("error", "error", asker.id)
    assert started == []


def test_the_devops_prompt_asks_for_user_wide_tools():
    # Found live: an implement run works in the feature worktree, the devops run inherits it
    # and wrote redis into that checkout's mise.toml; the proof starts services from the
    # workspace's main checkout, where `mise exec -- redis-server` found nothing.
    from app.services.agent_orchestration import build_devops_prompt

    prompt = build_devops_prompt(
        AgentRequest(from_role="developer", to_role="devops", need="Redis", status="pending")
    )

    assert "mise use -g" in prompt
    assert "main checkout" in prompt
