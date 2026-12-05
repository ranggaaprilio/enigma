from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.workspaces import WorkspaceStatus


class WorkspaceStatusCounts(BaseModel):
    creating: int = 0
    ready: int = 0
    busy: int = 0
    error: int = 0
    stopped: int = 0


class DashboardProjectItem(BaseModel):
    id: UUID
    name: str
    slug: str
    description: str | None
    team_count: int
    workspace_count: int
    created_at: datetime


class DashboardWorkspaceItem(BaseModel):
    id: UUID
    name: str
    status: WorkspaceStatus
    project_id: UUID | None
    project_name: str | None
    team_id: UUID | None
    team_name: str | None
    created_at: datetime


class DashboardSummaryResponse(BaseModel):
    projects_total: int
    teams_total: int
    workspaces_total: int
    workspaces_by_status: WorkspaceStatusCounts
    recent_projects: list[DashboardProjectItem]
    recent_workspaces: list[DashboardWorkspaceItem]


class ReviewQueueItem(BaseModel):
    """One gate waiting for the caller's decision (Plan 11 B8)."""

    type: Literal["verification_run", "spec_phase", "spec_qa"]
    # The verification run's id, the spec phase row's id, or (spec_qa: QA probes waiting for
    # approval before implement, Plan 12 C4b) the workflow's id.
    id: UUID
    workspace_id: UUID
    workspace_name: str
    # The run's plan (shortened) or the Spec Kit feature's name.
    title: str
    # verification_run only: what produced it. "manual" = started from the Verify tab;
    # "setup" = the proof of a setup run's command proposals (Plan 11 B5).
    source: Literal["agent_run", "spec_workflow", "manual", "setup"] | None = None
    source_agent_run_id: UUID | None = None
    spec_workflow_id: UUID | None = None
    # spec_phase only: the phase waiting for approval.
    phase: str | None = None
    updated_at: datetime


class ReviewQueueResponse(BaseModel):
    items: list[ReviewQueueItem]
