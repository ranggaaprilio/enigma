from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project, ProjectMember, Team, TeamMember
from app.models.user import User
from app.services.utils import slugify


class ProjectNotFoundError(Exception):
    pass


class ProjectPermissionError(Exception):
    pass


class ProjectMemberNotFoundError(Exception):
    pass


class TeamNotFoundError(Exception):
    pass


class TeamPermissionError(Exception):
    pass


class TeamMemberNotFoundError(Exception):
    pass


class TeamMemberUserNotFoundError(Exception):
    """No registered user has that email."""


class ProjectMembershipRequiredError(Exception):
    """A team lead cannot add someone to a project with several teams: an admin must."""


# A team role implies at least this project role: a project membership is what lets a team
# member see the team at all (``_require_team_access``).
_PROJECT_ROLE_FOR_TEAM_ROLE = {"lead": "member", "member": "member", "viewer": "viewer"}
_PROJECT_ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2}


class SqlAlchemyProjectService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── helpers ──────────────────────────────────────────────────────────────

    async def _require_project_member(self, project_id: UUID, user_id: UUID) -> ProjectMember:
        result = await self.session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise ProjectNotFoundError
        return member

    async def _require_project_admin(self, project_id: UUID, user_id: UUID) -> ProjectMember:
        member = await self._require_project_member(project_id, user_id)
        if member.role != "admin":
            raise ProjectPermissionError
        return member

    async def _get_project(self, project_id: UUID) -> Project:
        project = await self.session.get(Project, project_id)
        if project is None:
            raise ProjectNotFoundError
        return project

    # ── project CRUD ─────────────────────────────────────────────────────────

    async def list_accessible(self, user_id: UUID) -> list[Project]:
        result = await self.session.execute(
            select(Project)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(ProjectMember.user_id == user_id)
            .order_by(Project.created_at)
        )
        return list(result.scalars().all())

    async def get_accessible(self, project_id: UUID, user_id: UUID) -> Project:
        await self._require_project_member(project_id, user_id)
        return await self._get_project(project_id)

    async def create(
        self,
        name: str,
        created_by_id: UUID,
        description: str | None = None,
    ) -> Project:
        project = Project(
            name=name,
            slug=slugify(name, fallback="project"),
            description=description,
            created_by=created_by_id,
        )
        self.session.add(project)
        await self.session.flush()

        member = ProjectMember(
            project_id=project.id,
            user_id=created_by_id,
            role="admin",
        )
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(project)
        return project

    async def update(
        self,
        project_id: UUID,
        user_id: UUID,
        name: str | None = None,
        description: str | None = None,
    ) -> Project:
        await self._require_project_admin(project_id, user_id)
        project = await self._get_project(project_id)
        if name is not None:
            project.name = name
            project.slug = slugify(name, fallback="project")
        if description is not None:
            project.description = description
        self.session.add(project)
        await self.session.commit()
        await self.session.refresh(project)
        return project

    async def delete(self, project_id: UUID, user_id: UUID) -> None:
        await self._require_project_admin(project_id, user_id)
        project = await self._get_project(project_id)
        await self.session.delete(project)
        await self.session.commit()

    # ── project members ───────────────────────────────────────────────────────

    async def list_members(self, project_id: UUID, user_id: UUID) -> list[ProjectMember]:
        await self._require_project_member(project_id, user_id)
        result = await self.session.execute(
            select(ProjectMember)
            .where(ProjectMember.project_id == project_id)
            .order_by(ProjectMember.joined_at)
        )
        return list(result.scalars().all())

    async def add_member(
        self,
        project_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
        role: str,
    ) -> ProjectMember:
        await self._require_project_admin(project_id, actor_id)
        result = await self.session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == target_user_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            existing.role = role
            self.session.add(existing)
            await self.session.commit()
            await self.session.refresh(existing)
            return existing

        member = ProjectMember(
            project_id=project_id,
            user_id=target_user_id,
            role=role,
        )
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def update_member_role(
        self,
        project_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
        role: str,
    ) -> ProjectMember:
        await self._require_project_admin(project_id, actor_id)
        result = await self.session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == target_user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise ProjectMemberNotFoundError
        member.role = role
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def remove_member(
        self,
        project_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
    ) -> None:
        await self._require_project_admin(project_id, actor_id)
        result = await self.session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == target_user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise ProjectMemberNotFoundError
        await self.session.delete(member)
        await self.session.commit()

    # ── teams ─────────────────────────────────────────────────────────────────

    async def _require_team_access(self, team_id: UUID, user_id: UUID) -> Team:
        """Return team if user is a project member of the team's project."""
        team = await self.session.get(Team, team_id)
        if team is None:
            raise TeamNotFoundError
        await self._require_project_member(team.project_id, user_id)
        return team

    async def _require_team_write(self, team_id: UUID, user_id: UUID) -> Team:
        """Allow write if project admin OR team lead."""
        team = await self.session.get(Team, team_id)
        if team is None:
            raise TeamNotFoundError

        project_member_result = await self.session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == team.project_id,
                ProjectMember.user_id == user_id,
            )
        )
        pm = project_member_result.scalar_one_or_none()
        if pm is None:
            raise TeamNotFoundError

        if pm.role == "admin":
            return team

        tm_result = await self.session.execute(
            select(TeamMember).where(
                TeamMember.team_id == team_id,
                TeamMember.user_id == user_id,
            )
        )
        tm = tm_result.scalar_one_or_none()
        if tm is None or tm.role != "lead":
            raise TeamPermissionError
        return team

    async def list_teams(self, project_id: UUID, user_id: UUID) -> list[Team]:
        await self._require_project_member(project_id, user_id)
        result = await self.session.execute(
            select(Team).where(Team.project_id == project_id).order_by(Team.created_at)
        )
        return list(result.scalars().all())

    async def get_team(self, team_id: UUID, user_id: UUID) -> Team:
        return await self._require_team_access(team_id, user_id)

    async def create_team(
        self,
        project_id: UUID,
        name: str,
        created_by_id: UUID,
        description: str | None = None,
    ) -> Team:
        pm = await self._require_project_member(project_id, created_by_id)
        if pm.role == "viewer":
            raise TeamPermissionError

        team = Team(
            project_id=project_id,
            name=name,
            slug=slugify(name, fallback="team"),
            description=description,
            created_by=created_by_id,
        )
        self.session.add(team)
        await self.session.flush()

        member = TeamMember(
            team_id=team.id,
            user_id=created_by_id,
            role="lead",
        )
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(team)
        return team

    async def update_team(
        self,
        team_id: UUID,
        user_id: UUID,
        name: str | None = None,
        description: str | None = None,
    ) -> Team:
        team = await self._require_team_write(team_id, user_id)
        if name is not None:
            team.name = name
            team.slug = slugify(name, fallback="team")
        if description is not None:
            team.description = description
        self.session.add(team)
        await self.session.commit()
        await self.session.refresh(team)
        return team

    async def delete_team(self, team_id: UUID, user_id: UUID) -> None:
        team = await self.session.get(Team, team_id)
        if team is None:
            raise TeamNotFoundError
        await self._require_project_admin(team.project_id, user_id)
        await self.session.delete(team)
        await self.session.commit()

    # ── team members ─────────────────────────────────────────────────────────

    async def list_team_members(self, team_id: UUID, user_id: UUID) -> list[TeamMember]:
        await self._require_team_access(team_id, user_id)
        result = await self.session.execute(
            select(TeamMember).where(TeamMember.team_id == team_id).order_by(TeamMember.joined_at)
        )
        return list(result.scalars().all())

    async def add_team_member(
        self,
        team_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
        role: str,
    ) -> TeamMember:
        await self._require_team_write(team_id, actor_id)
        result = await self.session.execute(
            select(TeamMember).where(
                TeamMember.team_id == team_id,
                TeamMember.user_id == target_user_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            existing.role = role
            self.session.add(existing)
            await self.session.commit()
            await self.session.refresh(existing)
            return existing

        member = TeamMember(team_id=team_id, user_id=target_user_id, role=role)
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def add_team_member_by_email(
        self,
        team_id: UUID,
        actor_id: UUID,
        email: str,
        role: str,
    ) -> tuple[TeamMember, User]:
        """Plan 13 D4: add a registered user to a team *and* its project in one action.

        Same permission as ``add_team_member`` (project admin or team lead), and nobody gains
        access the actor could not already give:

        - A project admin may write the project row: a missing one at the role the team role
          needs, an existing one only ever raised (adding to a team never takes access away).
        - A team lead who is not a project admin never changes an existing project row, and may
          add a missing one (as ``viewer``, enough to reach the team) only while the project has
          this one team, where project access shows nothing beyond the team.
        """
        team = await self._require_team_write(team_id, actor_id)
        actor_is_admin = (
            await self.session.execute(
                select(ProjectMember.id).where(
                    ProjectMember.project_id == team.project_id,
                    ProjectMember.user_id == actor_id,
                    ProjectMember.role == "admin",
                )
            )
        ).scalar_one_or_none() is not None
        user = (
            await self.session.execute(select(User).where(User.email == email.strip().lower()))
        ).scalar_one_or_none()
        if user is None:
            raise TeamMemberUserNotFoundError

        wanted = _PROJECT_ROLE_FOR_TEAM_ROLE[role]
        project_member = (
            await self.session.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == team.project_id,
                    ProjectMember.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if project_member is None:
            if not actor_is_admin:
                team_count = await self.session.scalar(
                    select(func.count()).select_from(Team).where(Team.project_id == team.project_id)
                )
                if team_count != 1:
                    raise ProjectMembershipRequiredError
                wanted = "viewer"
            self.session.add(
                ProjectMember(project_id=team.project_id, user_id=user.id, role=wanted)
            )
        elif (
            actor_is_admin and _PROJECT_ROLE_RANK[project_member.role] < _PROJECT_ROLE_RANK[wanted]
        ):
            project_member.role = wanted

        member = (
            await self.session.execute(
                select(TeamMember).where(
                    TeamMember.team_id == team_id, TeamMember.user_id == user.id
                )
            )
        ).scalar_one_or_none()
        if member is None:
            member = TeamMember(team_id=team_id, user_id=user.id, role=role)
            self.session.add(member)
        else:
            member.role = role
        await self.session.commit()
        await self.session.refresh(member)
        return member, user

    async def can_see_member_details(self, team_id: UUID, user_id: UUID) -> bool:
        """Members' emails and names are for the team itself and the project's admins."""
        team = await self.session.get(Team, team_id)
        if team is None:
            return False
        in_team = await self.session.scalar(
            select(TeamMember.id).where(
                TeamMember.team_id == team_id, TeamMember.user_id == user_id
            )
        )
        if in_team is not None:
            return True
        admin = await self.session.scalar(
            select(ProjectMember.id).where(
                ProjectMember.project_id == team.project_id,
                ProjectMember.user_id == user_id,
                ProjectMember.role == "admin",
            )
        )
        return admin is not None

    async def users_by_id(self, user_ids: list[UUID]) -> dict[UUID, User]:
        if not user_ids:
            return {}
        result = await self.session.execute(select(User).where(User.id.in_(user_ids)))
        return {user.id: user for user in result.scalars().all()}

    async def update_team_member_role(
        self,
        team_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
        role: str,
    ) -> TeamMember:
        await self._require_team_write(team_id, actor_id)
        result = await self.session.execute(
            select(TeamMember).where(
                TeamMember.team_id == team_id,
                TeamMember.user_id == target_user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise TeamMemberNotFoundError
        member.role = role
        self.session.add(member)
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def remove_team_member(
        self,
        team_id: UUID,
        actor_id: UUID,
        target_user_id: UUID,
    ) -> None:
        await self._require_team_write(team_id, actor_id)
        result = await self.session.execute(
            select(TeamMember).where(
                TeamMember.team_id == team_id,
                TeamMember.user_id == target_user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise TeamMemberNotFoundError
        await self.session.delete(member)
        await self.session.commit()
