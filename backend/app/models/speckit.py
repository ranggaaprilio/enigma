import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.worktree import PullRequest

# Spec Kit phases, in pipeline order.
SPEC_PHASES = (
    "constitution",
    "specify",
    "clarify",
    "plan",
    "analyze",
    "tasks",
    "implement",
)
SPEC_WORKFLOW_STATUSES = ("pending", "running", "awaiting_review", "completed", "error")
SPEC_PHASE_STATUSES = (
    "pending",
    "running",
    "awaiting_review",
    "approved",
    "changes_requested",
    "completed",
    "error",
)
# Plan 12 C4b: the QA gate between ``tasks`` and ``implement``. ``none``: no usable probes
# (never run, failed, or reset by a re-plan); ``running``: a qa run is writing them;
# ``proposed``: waiting for a person; ``approved``: they verify ``implement``.
SPEC_QA_STATUSES = ("none", "running", "proposed", "approved")


def _sql_in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class SpecWorkflow(Base):
    __tablename__ = "spec_workflows"
    __table_args__ = (
        CheckConstraint(
            f"status in ({_sql_in_list(SPEC_WORKFLOW_STATUSES)})",
            name="ck_spec_workflows_status",
        ),
        CheckConstraint(
            f"qa_status in ({_sql_in_list(SPEC_QA_STATUSES)})",
            name="ck_spec_workflows_qa_status",
        ),
        # A workflow's slug is also its branch name and its ``specs/<slug>`` directory, so
        # two workflows sharing one would silently write over each other on disk.
        UniqueConstraint(
            "workspace_id", "feature_slug", name="uq_spec_workflows_workspace_feature_slug"
        ),
        Index("ix_spec_workflows_workspace_id", "workspace_id"),
        Index("ix_spec_workflows_status", "status"),
        Index("ix_spec_workflows_current_phase", "current_phase"),
        Index("ix_spec_workflows_pull_request_id", "pull_request_id"),
        Index("ix_spec_workflows_qa_agent_run_id", "qa_agent_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    feature_name: Mapped[str] = mapped_column(String(200), nullable=False)
    feature_slug: Mapped[str] = mapped_column(String(220), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[str] = mapped_column(String(220), nullable=False)
    spec_dir: Mapped[str] = mapped_column(String(255), nullable=False)
    worktree_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Verification criteria for the ``implement`` phase (test_command, observe_port,
    # max_iterations). ``None``: fall back to the workspace's ``test`` command, or skip.
    verification: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # The pull request a completed workflow was handed over as (Plan 4).
    pull_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pull_requests.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Plan 12 C4b. ``qa_probes`` is a list of probe rows (verification/probes.py); a probe can
    # carry headers, in plaintext at rest like ``verification``'s. Written only by
    # ``proposed_probes.record_workflow_probes`` (the QA run) and the owner's approval.
    qa_probes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    qa_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    qa_agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Why the last QA run left no probes; shown on the QA card.
    qa_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    current_phase: Mapped[str] = mapped_column(String(32), nullable=False, default="specify")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    phases: Mapped[list["SpecPhase"]] = relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    # Eager (selectin) so async callers can serialise it without a lazy load.
    pull_request: Mapped["PullRequest | None"] = relationship(lazy="selectin")


class SpecPhase(Base):
    __tablename__ = "spec_phases"
    __table_args__ = (
        CheckConstraint(
            f"phase in ({_sql_in_list(SPEC_PHASES)})",
            name="ck_spec_phases_phase",
        ),
        CheckConstraint(
            f"status in ({_sql_in_list(SPEC_PHASE_STATUSES)})",
            name="ck_spec_phases_status",
        ),
        UniqueConstraint("workflow_id", "phase", name="uq_spec_phases_workflow_phase"),
        Index("ix_spec_phases_workflow_id", "workflow_id"),
        Index("ix_spec_phases_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("spec_workflows.id", ondelete="CASCADE"),
        nullable=False,
    )
    phase: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    artifact_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Plan 12 C8: the conversation an ``implement`` run belongs to (it can ask another role and
    # is continued in it). ``agent_run_id`` is the session's current run. NULL for other phases.
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_sessions.id", name="fk_spec_phases_session_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    workflow: Mapped[SpecWorkflow] = relationship(back_populates="phases")
