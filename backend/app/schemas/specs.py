from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.verification import ProbeSpec
from app.services.verification.probes import MAX_PROBES

SpecPhaseName = Literal[
    "constitution",
    "specify",
    "clarify",
    "plan",
    "analyze",
    "tasks",
    "implement",
]
SpecWorkflowStatus = Literal["pending", "running", "awaiting_review", "completed", "error"]
SpecQaStatus = Literal["none", "running", "proposed", "approved"]
SpecPhaseStatus = Literal[
    "pending",
    "running",
    "awaiting_review",
    "approved",
    "changes_requested",
    "completed",
    "error",
]


class SpecVerificationCriteria(BaseModel):
    """How the ``implement`` phase is verified before the workflow can complete."""

    test_command: str = Field(min_length=1, max_length=20_000)
    observe_port: int | None = Field(default=None, ge=1, le=65_535)
    max_iterations: int = Field(default=2, ge=1, le=20)
    probes: list[ProbeSpec] = Field(default_factory=list, max_length=MAX_PROBES)

    @field_validator("test_command")
    @classmethod
    def strip_command(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value cannot be empty")
        return stripped


class SpecWorkflowCreateRequest(BaseModel):
    feature_name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=40_000)
    verification: SpecVerificationCriteria | None = None

    @field_validator("feature_name", "description")
    @classmethod
    def normalize(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value cannot be empty")
        return stripped


class SpecQaProbeEdit(ProbeSpec):
    """One probe of an edited QA list (Plan 12 C4b).

    ``index`` names the proposed probe it came from: a header value returned masked (``***``)
    is then kept from that probe instead of being overwritten with the mask.
    """

    index: int | None = Field(default=None, ge=0, lt=MAX_PROBES)


class SpecQaApproveRequest(BaseModel):
    # Omitted: approve the proposed list as it is.
    probes: list[SpecQaProbeEdit] | None = Field(
        default=None, min_length=1, max_length=MAX_PROBES
    )
    # The QA run whose list the person was shown; a newer list is refused (409).
    agent_run_id: UUID | None = None


class RequestChangesRequest(BaseModel):
    notes: str = Field(min_length=1, max_length=20_000)

    @field_validator("notes")
    @classmethod
    def normalize_notes(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Notes cannot be empty")
        return stripped


class SpecPhaseResponse(BaseModel):
    id: UUID
    workflow_id: UUID
    phase: SpecPhaseName
    status: SpecPhaseStatus
    artifact_path: str | None
    agent_run_id: UUID | None
    # Plan 12 C8: the implement run's conversation (its requests are listed by it), and the
    # current attempt's totals over every run that worked for it (filled on workflow reads).
    session_id: UUID | None = None
    tokens_used: int | None = None
    estimated_cost: float | None = None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    review_notes: str | None
    attempt: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SpecPullRequestSummary(BaseModel):
    number: int
    url: str
    state: str

    model_config = ConfigDict(from_attributes=True)


def _mask_probe_headers(probes: list) -> list:
    return [
        {**probe, "headers": dict.fromkeys(probe["headers"], "***")}
        if isinstance(probe, dict) and isinstance(probe.get("headers"), dict)
        else probe
        for probe in probes
    ]


class SpecWorkflowResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    user_id: UUID
    feature_name: str
    feature_slug: str
    description: str
    branch: str
    spec_dir: str
    worktree_path: str | None
    verification: dict | None = None

    @field_validator("verification")
    @classmethod
    def _hide_probe_headers(cls, value: dict | None) -> dict | None:
        # Plan 11 B6: probe headers can hold credentials; they are kept to run the probes
        # and never returned (only their names are).
        if not value or not value.get("probes"):
            return value
        return {**value, "probes": _mask_probe_headers(value["probes"])}

    # Plan 12 C4b: the QA gate before ``implement``.
    qa_status: SpecQaStatus = "none"
    qa_probes: list | None = None
    qa_agent_run_id: UUID | None = None
    qa_note: str | None = None

    @field_validator("qa_probes")
    @classmethod
    def _hide_qa_probe_headers(cls, value: list | None) -> list | None:
        return _mask_probe_headers(value) if value else value

    pull_request: SpecPullRequestSummary | None = None
    status: SpecWorkflowStatus
    current_phase: SpecPhaseName
    created_at: datetime
    updated_at: datetime
    phases: list[SpecPhaseResponse]

    model_config = ConfigDict(from_attributes=True)


class SpecArtifactResponse(BaseModel):
    phase: SpecPhaseName
    path: str | None
    content: str


class SpecArtifactItem(BaseModel):
    name: str
    path: str


class SpecArtifactListResponse(BaseModel):
    phase: SpecPhaseName
    items: list[SpecArtifactItem]


class OpenQuestion(BaseModel):
    id: str
    category: str | None = None
    severity: str | None = None
    location: str | None = None
    summary: str | None = None
    recommendation: str | None = None


class OpenQuestionsResponse(BaseModel):
    phase: SpecPhaseName
    items: list[OpenQuestion]


class AnalyzeAnswer(BaseModel):
    id: str = Field(min_length=1)
    answer: str = Field(min_length=1, max_length=20_000)

    @field_validator("id", "answer")
    @classmethod
    def normalize(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value cannot be empty")
        return stripped


class AnalyzeAnswersRequest(BaseModel):
    answers: list[AnalyzeAnswer] = Field(min_length=1)
