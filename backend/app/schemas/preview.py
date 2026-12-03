from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

PreviewSessionStatus = Literal["active", "stopped", "error"]
PreviewAvailability = Literal["inactive", "active", "stopped", "error"]


class PreviewSessionResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    port: int
    public_url: str
    status: PreviewSessionStatus
    created_at: datetime
    last_seen_at: datetime
    # The worktree this preview belongs to (None = base clone) and its branch.
    worktree_id: UUID | None = None
    branch: str | None = None
    # Which workspace service this preview was detected for (Epic 11); None for a session
    # detected via the legacy single-port scan, before any service row claimed the port.
    service_id: UUID | None = None

    model_config = ConfigDict(from_attributes=True)


class PreviewDetectResponse(BaseModel):
    status: PreviewAvailability
    session: PreviewSessionResponse | None = None


# ---------------------------------------------------------------------------
# Epic 13: composed preview descriptor
# ---------------------------------------------------------------------------

PreviewHealth = Literal["unknown", "starting", "healthy", "unhealthy"]
EntryPointSource = Literal["explicit", "inferred"]


class PreviewCompositionServiceResponse(BaseModel):
    service_id: UUID
    custom_command_id: UUID | None = None
    name: str
    role: str
    kind: str
    port: int | None = None
    status: str
    health_status: PreviewHealth = "unknown"
    health_checked_at: datetime | None = None
    is_entry_point: bool
    entry_point_source: EntryPointSource
    branch: str | None = None
    worktree_id: UUID | None = None
    preview_session_id: UUID | None = None
    # Rotates hourly by default -- the frontend labels it "temporary link".
    capability_url: str | None = None
    capability_url_rotates: bool = True
    localhost_url: str | None = None
    service_class: Literal["web", "api", "other"] = "other"

    model_config = ConfigDict(from_attributes=True)


class PreviewCompositionResponse(BaseModel):
    workspace_id: UUID
    proxy_base_url: str
    entry_point_service_id: UUID | None = None
    services: list[PreviewCompositionServiceResponse]

    model_config = ConfigDict(from_attributes=True)
