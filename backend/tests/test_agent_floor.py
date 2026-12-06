# ruff: noqa: F811  (db_session is an imported pytest fixture)
"""Plan 12 C6: the floor endpoint, one read of everything a conversation's floor view draws.

It adds no state: the runs of a session, the handler runs its requests started and the reviewer
runs of its latest verification (neither has a ``session_id``), the requests, and that
verification's status with its evidence kinds. Verification reads need drive rights everywhere
else, so a viewer gets the runs and requests only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import auth as auth_module
from app.db.session import get_db_session
from app.main import app
from app.models import (
    AgentRequest,
    AgentRun,
    AgentSession,
    Project,
    SpecPhase,
    SpecWorkflow,
    Team,
    TeamMember,
    VerificationEvidence,
    VerificationRun,
)
from tests.run_fixtures import db_session, seed  # noqa: F401
from tests.test_verification_api import override_get_current_user

T0 = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
async def api(db_session):
    session, _ = db_session

    async def _session():
        yield session

    app.dependency_overrides[get_db_session] = _session
    yield session
    app.dependency_overrides.clear()


async def _get(workspace_id, session_id):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(
            f"/workspaces/{workspace_id}/agent/floor", params={"session_id": str(session_id)}
        )


async def _as(user) -> None:
    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(
        user
    )


def _run(user, workspace, *, minute, role="developer", status="completed", session_id=None):
    # Explicit times: now() is the transaction's start, and a test runs in one transaction.
    return AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        session_id=session_id,
        prompt="secret prompt text",
        status=status,
        provider="mock",
        model="mock-agent",
        role=role,
        started_at=T0 + timedelta(minutes=minute),
    )


async def _floor(session):
    """A conversation that asked devops for Redis, was answered, verified and reviewed."""
    user, workspace = await seed(session)
    conversation = AgentSession(workspace_id=workspace.id, user_id=user.id)
    session.add(conversation)
    await session.flush()
    asker = _run(user, workspace, minute=0, session_id=conversation.id)
    handler = _run(user, workspace, minute=1, role="devops")
    answer = _run(user, workspace, minute=2, session_id=conversation.id)
    reviewer = _run(user, workspace, minute=3, role="reviewer", status="executing")
    old_reviewer = _run(user, workspace, minute=4, role="reviewer")
    unrelated = _run(user, workspace, minute=5, role="devops")
    session.add_all([asker, handler, answer, reviewer, old_reviewer, unrelated])
    await session.flush()
    request = AgentRequest(
        workspace_id=workspace.id,
        session_id=conversation.id,
        from_run_id=asker.id,
        from_role="developer",
        to_role="devops",
        need="Redis",
        status="fulfilled",
        result="Redis is listening",
        handler_run_id=handler.id,
        answer_run_id=answer.id,
    )
    older = VerificationRun(
        workspace_id=workspace.id,
        plan_ref="older",
        status="rejected",
        source_agent_run_id=asker.id,
        created_at=T0,
    )
    latest = VerificationRun(
        workspace_id=workspace.id,
        plan_ref="latest",
        status="reviewing",
        source_agent_run_id=answer.id,
        reviewer_run_id=reviewer.id,
        created_at=T0 + timedelta(minutes=3),
    )
    session.add_all([request, older, latest])
    await session.flush()
    session.add_all(
        [
            VerificationEvidence(
                run_id=latest.id,
                kind="test",
                status="passed",
                detail={"exit_code": 0, "output": "secret test output"},
                created_at=T0 + timedelta(minutes=3),
            ),
            VerificationEvidence(
                run_id=latest.id,
                kind="review",
                status="failed",
                detail={
                    "agent_run_id": str(old_reviewer.id),
                    "findings": [{"severity": "blocking", "summary": "secret finding"}],
                },
                created_at=T0 + timedelta(minutes=4),
            ),
        ]
    )
    await session.commit()
    return {
        "user": user,
        "workspace": workspace,
        "conversation": conversation,
        "asker": asker,
        "handler": handler,
        "answer": answer,
        "reviewer": reviewer,
        "old_reviewer": old_reviewer,
        "unrelated": unrelated,
        "request": request,
        "latest": latest,
    }


async def test_the_floor_holds_a_conversations_runs_requests_and_latest_verification(api):
    f = await _floor(api)
    await _as(f["user"])

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session_id"] == str(f["conversation"].id)
    # Oldest first; the handler and both reviewer runs have no session and are still there.
    assert [(run["id"], run["role"]) for run in body["runs"]] == [
        (str(f["asker"].id), "developer"),
        (str(f["handler"].id), "devops"),
        (str(f["answer"].id), "developer"),
        (str(f["reviewer"].id), "reviewer"),
        (str(f["old_reviewer"].id), "reviewer"),
    ]
    assert body["runs"][3]["status"] == "executing"
    assert set(body["runs"][0]) == {"id", "role", "status", "started_at", "completed_at"}
    [request] = body["requests"]
    assert request["need"] == "Redis" and request["result"] == "Redis is listening"
    assert request["handler_run_id"] == str(f["handler"].id)
    assert request["answer_run_id"] == str(f["answer"].id)
    verification = body["verification"]
    assert verification["id"] == str(f["latest"].id)
    assert verification["status"] == "reviewing"
    assert verification["source_agent_run_id"] == str(f["answer"].id)
    assert verification["reviewer_run_id"] == str(f["reviewer"].id)
    assert verification["evidence"] == [
        {"kind": "test", "status": "passed", "agent_run_id": None},
        {"kind": "review", "status": "failed", "agent_run_id": str(f["old_reviewer"].id)},
    ]
    assert body["probes_count"] == 0
    # Markers only: no prompt, no output, no finding text.
    assert "secret" not in response.text


async def test_the_floor_counts_the_qa_probes_and_never_returns_them(api):
    session = api
    f = await _floor(session)
    f["conversation"].proposed_criteria = {
        "probes": [
            {"method": "GET", "path": "/health", "expect_status": 200},
            {
                "method": "GET",
                "path": "/me",
                "expect_status": 200,
                "headers": {"authorization": "secret-token"},
            },
        ],
        "role": "qa",
    }
    await session.commit()
    await _as(f["user"])

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.json()["probes_count"] == 2
    assert "secret-token" not in response.text
    assert "/health" not in response.text


async def test_an_empty_conversation_is_an_empty_floor(api):
    session = api
    user, workspace = await seed(session)
    conversation = AgentSession(workspace_id=workspace.id, user_id=user.id)
    session.add(conversation)
    await session.commit()
    await _as(user)

    response = await _get(workspace.id, conversation.id)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "session_id": str(conversation.id),
        "runs": [],
        "requests": [],
        "verification": None,
        "probes_count": 0,
    }


async def test_a_viewer_sees_runs_and_requests_but_no_verification(api):
    """Every verification read needs drive rights; the floor must not be a way around that."""
    session = api
    f = await _floor(session)
    viewer, _ = await seed(session)
    project = Project(name="P", slug=f"p-{uuid4().hex[:6]}")
    session.add(project)
    await session.flush()
    team = Team(project_id=project.id, name="T", slug=f"t-{uuid4().hex[:6]}")
    session.add(team)
    await session.flush()
    session.add(TeamMember(team_id=team.id, user_id=viewer.id, role="viewer"))
    f["workspace"].team_id = team.id
    await session.commit()
    await _as(viewer)

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification"] is None
    # The reviewer runs are found through the verification, so they are not listed either.
    assert [run["id"] for run in body["runs"]] == [
        str(f["asker"].id),
        str(f["handler"].id),
        str(f["answer"].id),
    ]
    assert len(body["requests"]) == 1


async def test_the_floor_is_hidden_from_someone_outside_the_workspace(api):
    session = api
    f = await _floor(session)
    stranger, _ = await seed(session)
    await session.commit()
    await _as(stranger)

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.status_code == 404
    assert "Redis" not in response.text


async def test_a_session_of_another_workspace_is_not_found(api):
    """The caller can open their own workspace; that must not open someone else's session."""
    session = api
    f = await _floor(session)
    stranger, own_workspace = await seed(session)
    await session.commit()
    await _as(stranger)

    response = await _get(own_workspace.id, f["conversation"].id)

    assert response.status_code == 404
    assert "Redis" not in response.text


async def _spec_floor(session):
    """A Spec Kit implement conversation whose workflow is being verified, with a fix running.

    The verification is linked to the workflow, not to a run, and the fix run has no session.
    """
    user, workspace = await seed(session)
    conversation = AgentSession(workspace_id=workspace.id, user_id=user.id, created_at=T0)
    other = AgentSession(workspace_id=workspace.id, user_id=user.id, created_at=T0)
    session.add_all([conversation, other])
    await session.flush()
    workflow = SpecWorkflow(
        workspace_id=workspace.id,
        user_id=user.id,
        feature_name="Users",
        description="users api",
        feature_slug="001-users",
        branch="001-users",
        spec_dir="specs/001-users",
    )
    session.add(workflow)
    await session.flush()
    implement = _run(user, workspace, minute=0, session_id=conversation.id)
    fix = _run(user, workspace, minute=2, status="executing")
    done_fix = _run(user, workspace, minute=1)
    session.add_all([implement, fix, done_fix])
    await session.flush()
    session.add(
        SpecPhase(
            workflow_id=workflow.id,
            phase="implement",
            status="awaiting_review",
            agent_run_id=implement.id,
            session_id=conversation.id,
        )
    )
    stale = VerificationRun(
        workspace_id=workspace.id,
        plan_ref="earlier attempt",
        status="rejected",
        spec_workflow_id=workflow.id,
        created_at=T0 - timedelta(minutes=5),
    )
    verification = VerificationRun(
        workspace_id=workspace.id,
        plan_ref="spec",
        status="fixing",
        spec_workflow_id=workflow.id,
        agent_run_id=fix.id,
        iteration=1,
        created_at=T0 + timedelta(minutes=1),
    )
    session.add_all([stale, verification])
    await session.flush()
    session.add(
        VerificationEvidence(
            run_id=verification.id,
            kind="fix",
            status="passed",
            detail={"agent_run_id": str(done_fix.id)},
            created_at=T0 + timedelta(minutes=2),
        )
    )
    await session.commit()
    return {
        "user": user,
        "workspace": workspace,
        "conversation": conversation,
        "other": other,
        "implement": implement,
        "fix": fix,
        "done_fix": done_fix,
        "verification": verification,
    }


async def test_a_spec_kit_implement_floor_holds_its_workflows_verification_and_fix_runs(api):
    f = await _spec_floor(api)
    await _as(f["user"])

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.status_code == 200, response.text
    body = response.json()
    verification = body["verification"]
    assert verification["id"] == str(f["verification"].id)
    assert verification["status"] == "fixing"
    assert verification["source_agent_run_id"] is None
    assert verification["evidence"] == [
        {"kind": "fix", "status": "passed", "agent_run_id": str(f["done_fix"].id)}
    ]
    assert "fix_run_id" not in verification
    # Both fix runs have no session; they are found through the verification.
    assert [run["id"] for run in body["runs"]] == [
        str(f["implement"].id),
        str(f["done_fix"].id),
        str(f["fix"].id),
    ]


async def test_another_conversation_does_not_get_the_workflows_verification(api):
    f = await _spec_floor(api)
    await _as(f["user"])

    response = await _get(f["workspace"].id, f["other"].id)

    assert response.status_code == 200, response.text
    assert response.json()["verification"] is None
    assert response.json()["runs"] == []


async def test_a_viewer_gets_no_spec_kit_verification_and_no_fix_runs(api):
    session = api
    f = await _spec_floor(session)
    viewer, _ = await seed(session)
    project = Project(name="P", slug=f"p-{uuid4().hex[:6]}")
    session.add(project)
    await session.flush()
    team = Team(project_id=project.id, name="T", slug=f"t-{uuid4().hex[:6]}")
    session.add(team)
    await session.flush()
    session.add(TeamMember(team_id=team.id, user_id=viewer.id, role="viewer"))
    f["workspace"].team_id = team.id
    await session.commit()
    await _as(viewer)

    response = await _get(f["workspace"].id, f["conversation"].id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification"] is None
    assert [run["id"] for run in body["runs"]] == [str(f["implement"].id)]


async def test_the_floor_needs_a_session_id(api):
    session = api
    user, workspace = await seed(session)
    await session.commit()
    await _as(user)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/workspaces/{workspace.id}/agent/floor")

    assert response.status_code == 422
