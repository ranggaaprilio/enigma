"""A single team never sees the hierarchy (Plan 13 step D4).

The data model stays Project -> Team -> Workspace: team membership is how anyone but a
workspace's owner reaches it (``services/access.py``), and budgets are scoped to teams. For one
team that hierarchy is ceremony, so this module makes it automatic and lets the UI hide it:

- ``insert_defaults`` gives the first user (the owner) one project and one team, as plain rows
  inside the caller's transaction (registration).
- ``ensure_defaults`` does the same lazily for an installation that has users but no project.
- ``home`` tells the UI, per caller, whether to skip the project/team choosers, and holds the
  one rule for "the default team": the oldest team of the oldest project the caller can access.

Nobody gains access here: only the owner is ever added automatically. A later registrant stays
outside until an admin or lead adds them (``add_team_member_by_email`` in ``projects.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, ProjectMember, Team, TeamMember, User
from app.services.utils import slugify

DEFAULT_PROJECT_NAME = "My project"
DEFAULT_TEAM_NAME = "My team"
# Serialises the lazy path, so two concurrent first requests create one project, not two.
_DEFAULTS_LOCK = "enigma:default_team"

HomeMode = Literal["single", "multi", "none"]


@dataclass(frozen=True)
class Home:
    mode: HomeMode
    project_id: UUID | None = None
    project_name: str | None = None
    team_id: UUID | None = None
    team_name: str | None = None


async def insert_defaults(session: AsyncSession, owner: User) -> Team:
    """Add the default project and team with ``owner`` as admin and lead. Flushes, never commits."""
    project = Project(
        name=DEFAULT_PROJECT_NAME,
        slug=slugify(DEFAULT_PROJECT_NAME, fallback="project"),
        created_by=owner.id,
    )
    session.add(project)
    await session.flush()
    session.add(ProjectMember(project_id=project.id, user_id=owner.id, role="admin"))
    team = Team(
        project_id=project.id,
        name=DEFAULT_TEAM_NAME,
        slug=slugify(DEFAULT_TEAM_NAME, fallback="team"),
        created_by=owner.id,
    )
    session.add(team)
    await session.flush()
    session.add(TeamMember(team_id=team.id, user_id=owner.id, role="lead"))
    await session.flush()
    return team


async def installation_has_project(session: AsyncSession) -> bool:
    return (await session.scalar(select(func.count()).select_from(Project))) > 0


async def ensure_defaults(session: AsyncSession, user: User) -> bool:
    """The lazy path: give an existing owner the defaults if the installation has no project.

    Only the owner, only while no project exists anywhere, and idempotent under concurrency.
    Returns whether this call created them (and committed).
    """
    if user.role != "owner" or await installation_has_project(session):
        return False
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(_DEFAULTS_LOCK, 0)))
    )
    if await installation_has_project(session):  # another request won the race
        await session.commit()
        return False
    await insert_defaults(session, user)
    await session.commit()
    return True


async def _accessible_projects(session: AsyncSession, user_id: UUID) -> list[Project]:
    result = await session.execute(
        select(Project)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == user_id)
        .order_by(Project.created_at, Project.id)
    )
    return list(result.scalars().all())


async def _teams_of(session: AsyncSession, project_id: UUID) -> list[Team]:
    result = await session.execute(
        select(Team).where(Team.project_id == project_id).order_by(Team.created_at, Team.id)
    )
    return list(result.scalars().all())


async def home(session: AsyncSession, user_id: UUID) -> Home:
    """``single``: exactly one accessible project with exactly one team (skip the choosers;
    that team is the default team).
    ``none``: no accessible project (nobody has added this user yet). ``multi``: anything else."""
    projects = await _accessible_projects(session, user_id)
    if not projects:
        return Home(mode="none")
    if len(projects) > 1:
        return Home(mode="multi")
    project = projects[0]
    teams = await _teams_of(session, project.id)
    if len(teams) != 1:
        return Home(mode="multi")
    return Home(
        mode="single",
        project_id=project.id,
        project_name=project.name,
        team_id=teams[0].id,
        team_name=teams[0].name,
    )
