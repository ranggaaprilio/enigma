from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.verification.probes import MAX_PROBES, Probe, validate_probe

VerificationRunStatus = Literal[
    "planning",
    "testing",
    "fixing",
    "observing",
    "reviewing",
    "review",
    "approved",
    "rejected",
    "error",
]
VerificationEvidenceKind = Literal["test", "observation", "screenshot", "fix", "setup", "review"]
VerificationEvidenceStatus = Literal["passed", "failed", "observation_failed", "error"]


class ProbeSpec(BaseModel):
    """One API probe (Plan 11 B6): an HTTP request to the running app plus its expectation.

    ``path`` is relative to the app's own root. Headers are stored (in plaintext) with the
    criteria so a run can be resumed; their values are never returned or written to evidence.
    """

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    expect_status: int
    body: dict | list | str | None = None
    headers: dict[str, str] | None = None
    expect_json_contains: Any = None

    @model_validator(mode="after")
    def _check(self) -> "ProbeSpec":
        validate_probe(self.to_probe())  # InvalidProbeError is a ValueError: a 422
        return self

    def to_probe(self) -> Probe:
        return Probe(
            method=self.method,
            path=self.path,
            expect_status=self.expect_status,
            body=self.body,
            headers=self.headers or None,
            expect_json_contains=self.expect_json_contains,
        )


class VerificationRunCreateRequest(BaseModel):
    plan_ref: str = Field(min_length=1, max_length=4_000)
    test_command: str = Field(min_length=1, max_length=20_000)
    observe_port: int | None = Field(default=None, ge=1, le=65_535)
    cwd: str | None = Field(default=None, max_length=4_000)
    timeout: int | None = Field(default=None, ge=1, le=86_400)
    max_iterations: int = Field(default=1, ge=1, le=20)
    probes: list[ProbeSpec] = Field(default_factory=list, max_length=MAX_PROBES)

    @field_validator("plan_ref", "test_command", "cwd")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class AgentRunVerifyRequest(BaseModel):
    """Verify an agent run (Plan 9). Empty = derive the criteria from the run's context."""

    test_command: str | None = Field(default=None, max_length=20_000)
    observe_port: int | None = Field(default=None, ge=1, le=65_535)
    max_iterations: int | None = Field(default=None, ge=1, le=20)
    probes: list[ProbeSpec] = Field(default_factory=list, max_length=MAX_PROBES)

    @field_validator("test_command")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class VerificationEvidenceResponse(BaseModel):
    id: UUID
    kind: VerificationEvidenceKind
    status: VerificationEvidenceStatus
    detail: dict
    path: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class VerificationRunResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    plan_ref: str
    status: VerificationRunStatus
    spec_workflow_id: UUID | None = None
    source_agent_run_id: UUID | None = None
    # Plan 11 B5: "setup" = the proof of a setup run's command proposals.
    kind: Literal["change", "setup"] = "change"
    setup_agent_run_id: UUID | None = None
    # Plan 12 C5: the reviewer run of the round in progress (set while ``reviewing``).
    reviewer_run_id: UUID | None = None
    # Plan 12 C3: set when Enigma approved the run without a person ("additive").
    auto_approved_reason: str | None = None
    created_at: datetime

    @field_validator("kind", mode="before")
    @classmethod
    def _default_kind(cls, value: str | None) -> str:
        # An unsaved row (tests, fakes) has no column default yet.
        return value or "change"
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class VerificationRunDetailResponse(VerificationRunResponse):
    evidence: list[VerificationEvidenceResponse] = Field(default_factory=list)
