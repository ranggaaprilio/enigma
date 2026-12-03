"""Plan 11 B8: the review queue lists the gates the caller can decide, newest first.

Verification runs in ``review`` need an owner, lead or member (``can_drive``); a Spec Kit-linked
run and a Spec Kit phase at ``awaiting_review`` need the workspace owner (the gate routes' own
rules), so an item never links to a 403/404. Rows are real Postgres rows; every user is fresh,
so the shared dev database's other rows never show up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.auth import get_current_user
from app.core.config import get_settings
from app.main import app
from app.models import (
    Project,
    ProjectMember,
    SpecPhase,
    SpecWorkflow,
    Team,
    TeamMember,
    User,
    VerificationRun,
    Workspace,
)
from app.services.dashboard import SqlAlchemyDashboardService

T0 = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
async def maker():
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _user(role: str = "developer") -> User:
    return User(
        id=uuid4(),
        email=f"{uuid4().hex}@example.com",
        password_hash="x",
        role=role,
        is_active=True,
    )


def _workspace(owner_id, team_id=None, name="Queue") -> Workspace:
    return Workspace(
        id=uuid4(),
        owner_id=owner_id,
        team_id=team_id,
        name=name,
        slug=uuid4().hex[:12],
        default_branch="main",
        runtime="opensandbox",
        status="ready",
        workspace_path="workspace",
    )


@pytest.fixture
async def world(maker):
    """Owner + lead/member/viewer on the team; a project member outside the team; a stranger
    who owns a workspace of their own in another project."""
    owner, lead, member, viewer, project_only, stranger = (_user("owner"),) + tuple(
        _user() for _ in range(5)
    )
    project = Project(id=uuid4(), name="P", slug=uuid4().hex[:12], created_by=owner.id)
    team = Team(id=uuid4(), project_id=project.id, name="T", slug="t", created_by=owner.id)
    other_project = Project(id=uuid4(), name="Q", slug=uuid4().hex[:12], created_by=stranger.id)
    other_team = Team(
        id=uuid4(), project_id=other_project.id, name="U", slug="u", created_by=stranger.id
    )
    team_ws = _workspace(owner.id, team.id, name="Team workspace")
    personal_ws = _workspace(owner.id, name="Personal")
    stranger_ws = _workspace(stranger.id, other_team.id, name="Elsewhere")
    users = [owner, lead, member, viewer, project_only, stranger]
    async with maker() as session:
        session.add_all(users)
        await session.flush()
        session.add_all([project, other_project])
        await session.flush()
        session.add_all([team, other_team])
        await session.flush()
        session.add_all(
            [
                TeamMember(team_id=team.id, user_id=lead.id, role="lead"),
                TeamMember(team_id=team.id, user_id=member.id, role="member"),
                TeamMember(team_id=team.id, user_id=viewer.id, role="viewer"),
                ProjectMember(project_id=project.id, user_id=project_only.id, role="member"),
                ProjectMember(project_id=project.id, user_id=member.id, role="member"),
                TeamMember(team_id=other_team.id, user_id=stranger.id, role="lead"),
            ]
        )
        session.add_all([team_ws, personal_ws, stranger_ws])
        await session.commit()
    w = SimpleNamespace(
        maker=maker,
        owner=owner,
        lead=lead,
        member=member,
        viewer=viewer,
        project_only=project_only,
        stranger=stranger,
        team_ws=team_ws,
        personal_ws=personal_ws,
        stranger_ws=stranger_ws,
    )
    yield w
    async with maker() as session:
        for ws in (team_ws, personal_ws, stranger_ws):
            await session.delete(await session.get(Workspace, ws.id))
        await session.flush()
        for project_id in (project.id, other_project.id):
            await session.delete(await session.get(Project, project_id))
        await session.flush()
        for user in users:
            await session.delete(await session.get(User, user.id))
        await session.commit()


async def _run(w, workspace, *, status="review", at=T0, workflow=None, plan_ref="Check sums"):
    async with w.maker() as session:
        run = VerificationRun(
            id=uuid4(),
            workspace_id=workspace.id,
            plan_ref=plan_ref,
            status=status,
            criteria={},
            created_by=workspace.owner_id,
            spec_workflow_id=workflow.id if workflow is not None else None,
            created_at=at,
            updated_at=at,
        )
        session.add(run)
        await session.commit()
        return run


async def _phase(w, workspace, phase="plan", *, status="awaiting_review", at=T0):
    async with w.maker() as session:
        workflow = SpecWorkflow(
            id=uuid4(),
            workspace_id=workspace.id,
            user_id=workspace.owner_id,
            feature_name="Sum feature",
            feature_slug=uuid4().hex[:12],
            description="d",
            branch="feature/sum",
            spec_dir="specs/sum",
            status="awaiting_review",
            current_phase=phase,
        )
        session.add(workflow)
        await session.flush()
        row = SpecPhase(
            id=uuid4(),
            workflow_id=workflow.id,
            phase=phase,
            status=status,
            created_at=at,
            updated_at=at,
        )
        session.add(row)
        await session.commit()
        return workflow, row


async def _queue(w, user, limit=50):
    async with w.maker() as session:
        return await SqlAlchemyDashboardService(session).review_queue(user.id, limit=limit)


async def test_a_team_member_sees_the_team_runs_in_review(world):
    w = world
    run = await _run(w, w.team_ws)
    await _run(w, w.team_ws, status="testing")
    await _run(w, w.team_ws, status="approved")

    for user in (w.owner, w.lead, w.member):
        items = await _queue(w, user)
        assert [(i.type, i.id) for i in items] == [("verification_run", run.id)]
        item = items[0]
        assert item.workspace_id == w.team_ws.id
        assert item.workspace_name == "Team workspace"
        assert item.title == "Check sums"
        assert item.source == "manual"


async def test_nobody_outside_the_gate_sees_it(world):
    w = world
    await _run(w, w.team_ws)
    await _run(w, w.personal_ws)
    await _phase(w, w.team_ws)

    # A viewer cannot decide; a project member outside the team cannot open the workspace;
    # the stranger has no access at all.
    for user in (w.viewer, w.project_only, w.stranger):
        assert await _queue(w, user) == []
    # The owner's personal workspace never reaches a team member.
    assert {i.workspace_id for i in await _queue(w, w.member)} == {w.team_ws.id}


async def test_spec_kit_gates_are_the_owners_alone(world):
    w = world
    workflow, phase = await _phase(w, w.team_ws, "plan")
    linked = await _run(w, w.team_ws, workflow=workflow, at=T0 + timedelta(minutes=1))

    owner_items = await _queue(w, w.owner)
    assert [(i.type, i.id) for i in owner_items] == [
        ("verification_run", linked.id),
        ("spec_phase", phase.id),
    ]
    assert owner_items[0].source == "spec_workflow"
    assert owner_items[0].spec_workflow_id == workflow.id
    assert owner_items[1].spec_workflow_id == workflow.id
    assert owner_items[1].phase == "plan"
    assert owner_items[1].title == "Sum feature"
    for user in (w.lead, w.member):
        assert await _queue(w, user) == []


async def test_implement_waiting_on_its_verification_is_listed_once(world):
    """With criteria, implement parks at awaiting_review while the linked run decides: the run
    is the gate (approve_phase('implement') is refused), so the phase is not listed too."""
    w = world
    workflow, _phase_row = await _phase(w, w.team_ws, "implement")
    for status in ("testing", "review"):
        async with w.maker() as session:
            await session.execute(
                VerificationRun.__table__.delete().where(
                    VerificationRun.spec_workflow_id == workflow.id
                )
            )
            await session.commit()
        run = await _run(w, w.team_ws, status=status, workflow=workflow)
        items = await _queue(w, w.owner)
        expected = [("verification_run", run.id)] if status == "review" else []
        assert [(i.type, i.id) for i in items] == expected


async def test_implement_is_listed_when_its_verification_ended(world):
    w = world
    workflow, phase = await _phase(w, w.team_ws, "implement")
    await _run(w, w.team_ws, status="error", workflow=workflow)

    assert [(i.type, i.id) for i in await _queue(w, w.owner)] == [("spec_phase", phase.id)]


async def test_newest_first_across_kinds_and_capped(world):
    w = world
    oldest = await _run(w, w.team_ws, at=T0)
    _wf, phase = await _phase(w, w.team_ws, at=T0 + timedelta(minutes=1))
    middle = await _run(w, w.personal_ws, at=T0 + timedelta(minutes=2))
    newest = await _run(w, w.team_ws, at=T0 + timedelta(minutes=3))

    items = await _queue(w, w.owner)
    assert [i.id for i in items] == [newest.id, middle.id, phase.id, oldest.id]
    assert [i.id for i in await _queue(w, w.owner, limit=2)] == [newest.id, middle.id]


async def test_a_long_plan_is_shortened_for_the_title(world):
    w = world
    await _run(w, w.team_ws, plan_ref="x" * 500)

    (item,) = await _queue(w, w.owner)
    assert len(item.title) <= 120 and item.title.endswith("…")


async def test_the_route_returns_the_callers_queue(world):
    w = world
    run = await _run(w, w.team_ws)

    async def _member():
        return w.member

    app.dependency_overrides[get_current_user] = _member
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/dashboard/review-queue")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [str(run.id)]
    assert body["items"][0]["type"] == "verification_run"


async def test_the_route_needs_a_session():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/dashboard/review-queue")

    assert response.status_code == 401
