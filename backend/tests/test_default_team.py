"""Plan 13 D4: a single team never sees the hierarchy, and nobody gains access they lack.

Every test runs inside one outer transaction that is rolled back. Sessions join it with
``create_savepoint``, so ``register_user`` (which opens its own transaction) and the services'
commits only ever touch savepoints. The suite shares the dev database, whose ``users`` and
``projects`` tables are never empty: the "first user" and "no project yet" conditions are
monkeypatched, never assumed.
"""

from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.security import hash_password
from app.models import Project, ProjectMember, Team, TeamMember, User, Workspace
from app.services import default_team
from app.services.access import resolve_workspace_role
from app.services.default_team import ensure_defaults, home, insert_defaults
from app.services.projects import (
    ProjectMembershipRequiredError,
    SqlAlchemyProjectService,
    TeamMemberUserNotFoundError,
    TeamPermissionError,
)
from app.services.users import SqlAlchemyUserStore


@pytest.fixture
async def session():
    engine = create_async_engine(get_settings().database_url)
    async with engine.connect() as conn:
        outer = await conn.begin()
        maker = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        async with maker() as db:
            yield db
        await outer.rollback()
    await engine.dispose()


async def make_user(db, role: str = "viewer") -> User:
    user = User(
        email=f"d4-{uuid4().hex[:10]}@example.com",
        password_hash=hash_password("password"),
        role=role,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def memberships(db, user_id) -> tuple[list[ProjectMember], list[TeamMember]]:
    projects = (
        await db.scalars(select(ProjectMember).where(ProjectMember.user_id == user_id))
    ).all()
    teams = (await db.scalars(select(TeamMember).where(TeamMember.user_id == user_id))).all()
    return list(projects), list(teams)


def own_projects_only(monkeypatch, db, user_id_ref: list) -> None:
    """Pretend the installation has a project only once ``user_id_ref[0]`` created one."""

    async def has_project(_session) -> bool:
        count = await db.scalar(
            select(func.count()).select_from(Project).where(Project.created_by == user_id_ref[0])
        )
        return count > 0

    monkeypatch.setattr(default_team, "installation_has_project", has_project)


# --- first user -----------------------------------------------------------------------


async def test_the_first_registrant_gets_a_project_and_team_as_admin_and_lead(session, monkeypatch):
    async def first(_self) -> bool:
        return True

    monkeypatch.setattr(SqlAlchemyUserStore, "_is_first_user", first)
    email = f"d4-owner-{uuid4().hex[:8]}@example.com"

    user = await SqlAlchemyUserStore(session).register_user(email, "Owner", hash_password("pw"))

    assert user.role == "owner"
    projects, teams = await memberships(session, user.id)
    assert [m.role for m in projects] == ["admin"]
    assert [m.role for m in teams] == ["lead"]
    team = await session.get(Team, teams[0].team_id)
    assert team.project_id == projects[0].project_id
    project = await session.get(Project, projects[0].project_id)
    assert (project.name, project.created_by) == ("My project", user.id)
    assert (team.name, team.created_by) == ("My team", user.id)
    result = await home(session, user.id)
    assert (result.mode, result.team_id, result.project_id) == (
        "single",
        team.id,
        team.project_id,
    )


async def test_a_later_registrant_gets_no_membership(session, monkeypatch):
    async def not_first(_self) -> bool:
        return False

    monkeypatch.setattr(SqlAlchemyUserStore, "_is_first_user", not_first)
    email = f"d4-later-{uuid4().hex[:8]}@example.com"

    user = await SqlAlchemyUserStore(session).register_user(email, None, hash_password("pw"))

    assert user.role == "viewer"
    assert await memberships(session, user.id) == ([], [])
    assert (await home(session, user.id)).mode == "none"


# --- the lazy path -----------------------------------------------------------------------


async def test_an_existing_owner_without_a_project_gets_the_defaults_once(session, monkeypatch):
    owner = await make_user(session, role="owner")
    own_projects_only(monkeypatch, session, [owner.id])

    assert await ensure_defaults(session, owner) is True
    assert await ensure_defaults(session, owner) is False  # idempotent

    projects, teams = await memberships(session, owner.id)
    assert ([m.role for m in projects], [m.role for m in teams]) == (["admin"], ["lead"])


async def test_the_lazy_path_never_touches_an_installation_that_has_a_project(session):
    owner = await make_user(session, role="owner")  # the dev database always has projects

    assert await ensure_defaults(session, owner) is False
    assert await memberships(session, owner.id) == ([], [])


async def test_the_lazy_path_is_for_the_owner_only(session, monkeypatch):
    viewer = await make_user(session)
    own_projects_only(monkeypatch, session, [viewer.id])

    assert await ensure_defaults(session, viewer) is False
    assert await memberships(session, viewer.id) == ([], [])


# --- home --------------------------------------------------------------------------------


async def test_home_is_single_for_one_team_and_multi_for_more(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    assert (await home(session, owner.id)).mode == "single"

    session.add(Team(project_id=team.project_id, name="Second", slug=f"s-{uuid4().hex[:6]}"))
    await session.flush()
    assert (await home(session, owner.id)).mode == "multi"


# --- access stays as it was ----------------------------------------------------------------


async def test_a_second_user_sees_no_team_workspace_until_added(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    workspace = Workspace(
        owner_id=owner.id,
        team_id=team.id,
        name="Team ws",
        slug=f"t-{uuid4().hex[:6]}",
        runtime="daytona",
        status="ready",
    )
    session.add(workspace)
    later = await make_user(session)
    await session.flush()

    assert await resolve_workspace_role(session, workspace, later.id) is None

    svc = SqlAlchemyProjectService(session)
    await svc.add_team_member_by_email(team.id, owner.id, later.email, "viewer")

    role = await resolve_workspace_role(session, workspace, later.id)
    assert role is not None and role.value == "team_viewer"
    assert (await home(session, later.id)).mode == "single"


async def test_personal_workspaces_stay_private(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    teammate = await make_user(session)
    await SqlAlchemyProjectService(session).add_team_member_by_email(
        team.id, owner.id, teammate.email, "member"
    )
    personal = Workspace(
        owner_id=teammate.id, name="Mine", slug=f"p-{uuid4().hex[:6]}", runtime="daytona"
    )
    session.add(personal)
    await session.flush()

    assert await resolve_workspace_role(session, personal, owner.id) is None
    assert (await resolve_workspace_role(session, personal, teammate.id)).value == "owner"


# --- adding people -------------------------------------------------------------------------


async def test_adding_by_email_writes_the_team_and_the_project_membership(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    newcomer = await make_user(session)

    member, user = await SqlAlchemyProjectService(session).add_team_member_by_email(
        team.id, owner.id, f"  {newcomer.email.upper()} ", "member"
    )

    assert (member.role, user.id) == ("member", newcomer.id)
    projects, teams = await memberships(session, newcomer.id)
    assert [(m.project_id, m.role) for m in projects] == [(team.project_id, "member")]
    assert [(m.team_id, m.role) for m in teams] == [(team.id, "member")]


async def test_adding_by_email_never_lowers_a_project_role(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    svc = SqlAlchemyProjectService(session)
    colleague = await make_user(session)
    await svc.add_team_member_by_email(team.id, owner.id, colleague.email, "member")

    await svc.add_team_member_by_email(team.id, owner.id, colleague.email, "viewer")
    await svc.add_team_member_by_email(team.id, owner.id, owner.email, "viewer")

    projects, teams = await memberships(session, colleague.id)
    assert ([m.role for m in projects], [m.role for m in teams]) == (["member"], ["viewer"])
    owner_projects, _ = await memberships(session, owner.id)
    assert [m.role for m in owner_projects] == ["admin"]


async def test_only_an_admin_or_lead_can_add_and_unknown_emails_are_refused(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    svc = SqlAlchemyProjectService(session)
    member = await make_user(session)
    await svc.add_team_member_by_email(team.id, owner.id, member.email, "member")
    outsider = await make_user(session)

    with pytest.raises(TeamPermissionError):
        await svc.add_team_member_by_email(team.id, member.id, outsider.email, "member")
    with pytest.raises(TeamMemberUserNotFoundError):
        await svc.add_team_member_by_email(team.id, owner.id, "nobody@example.invalid", "member")
    assert await memberships(session, outsider.id) == ([], [])


async def _lead_who_is_not_admin(session, owner, team):
    """A team lead whose project role is only ``member``."""
    lead = await make_user(session)
    svc = SqlAlchemyProjectService(session)
    await svc.add_team_member_by_email(team.id, owner.id, lead.email, "lead")
    return lead, svc


async def test_a_lead_adds_to_a_single_team_project_as_project_viewer_only(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    lead, svc = await _lead_who_is_not_admin(session, owner, team)
    newcomer = await make_user(session)

    await svc.add_team_member_by_email(team.id, lead.id, newcomer.email, "member")

    projects, teams = await memberships(session, newcomer.id)
    assert ([m.role for m in projects], [m.role for m in teams]) == (["viewer"], ["member"])


async def test_a_lead_cannot_add_to_a_project_with_several_teams(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    lead, svc = await _lead_who_is_not_admin(session, owner, team)
    session.add(Team(project_id=team.project_id, name="Other", slug=f"o-{uuid4().hex[:6]}"))
    await session.flush()
    outsider = await make_user(session)

    with pytest.raises(ProjectMembershipRequiredError):
        await svc.add_team_member_by_email(team.id, lead.id, outsider.email, "member")
    assert await memberships(session, outsider.id) == ([], [])


async def test_a_lead_never_changes_an_existing_project_role(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    lead, svc = await _lead_who_is_not_admin(session, owner, team)
    viewer = await make_user(session)
    await svc.add_team_member_by_email(team.id, owner.id, viewer.email, "viewer")

    await svc.add_team_member_by_email(team.id, lead.id, viewer.email, "lead")

    projects, teams = await memberships(session, viewer.id)
    assert ([m.role for m in projects], [m.role for m in teams]) == (["viewer"], ["lead"])


async def test_member_details_are_for_the_team_and_project_admins_only(session):
    owner = await make_user(session, role="owner")
    team = await insert_defaults(session, owner)
    svc = SqlAlchemyProjectService(session)
    teammate = await make_user(session)
    await svc.add_team_member_by_email(team.id, owner.id, teammate.email, "viewer")
    other_team = Team(project_id=team.project_id, name="Other", slug=f"o-{uuid4().hex[:6]}")
    session.add(other_team)
    await session.flush()
    elsewhere = await make_user(session)
    session.add(ProjectMember(project_id=team.project_id, user_id=elsewhere.id, role="member"))
    session.add(TeamMember(team_id=other_team.id, user_id=elsewhere.id, role="member"))
    await session.flush()

    assert await svc.can_see_member_details(team.id, owner.id) is True  # project admin
    assert await svc.can_see_member_details(team.id, teammate.id) is True  # in the team
    assert await svc.can_see_member_details(team.id, elsewhere.id) is False  # other team
