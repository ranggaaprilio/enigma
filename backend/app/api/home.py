"""Plan 13 D4: what the signed-in user's home is -- one team, several, or none yet."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import CURRENT_USER_DEP
from app.db.session import get_db_session
from app.models import User
from app.services.default_team import ensure_defaults, home

router = APIRouter(prefix="/home", tags=["home"])

DB_SESSION_DEP = Depends(get_db_session)


class HomeResponse(BaseModel):
    # single: one accessible project with one team (the UI skips the choosers);
    # multi: show them as before; none: nobody has added this user to a team yet.
    mode: Literal["single", "multi", "none"]
    project_id: UUID | None = None
    project_name: str | None = None
    team_id: UUID | None = None
    team_name: str | None = None


@router.get("", response_model=HomeResponse)
async def get_home(
    current_user: User = CURRENT_USER_DEP,
    session: AsyncSession = DB_SESSION_DEP,
) -> HomeResponse:
    # An installation with users but no project gives its owner the defaults on first visit.
    await ensure_defaults(session, current_user)
    result = await home(session, current_user.id)
    return HomeResponse(
        mode=result.mode,
        project_id=result.project_id,
        project_name=result.project_name,
        team_id=result.team_id,
        team_name=result.team_name,
    )
