import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

AGENT_RUN_STATUSES = ("thinking", "executing", "completed", "error", "stopped")
AGENT_EVENT_TYPES = ("status", "output_text", "tool_call", "tool_result", "error")
AGENT_FILE_CHANGE_STATUSES = ("created", "modified", "deleted", "renamed")
AGENT_SESSION_STATUSES = ("active", "archived")


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (
        CheckConstraint(
            "status in ('active', 'archived')",
            name="ck_agent_sessions_status",
        ),
        Index("ix_agent_sessions_workspace_id", "workspace_id"),
        Index("ix_agent_sessions_user_id", "user_id"),
        Index("ix_agent_sessions_status", "status"),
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
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    # Plan 12 C4a: the checks another role wrote for this conversation's work
    # (services/verification/proposed_probes.py): ``{"probes", "request_id", "agent_run_id",
    # "role"}``. Written only by a QA run answering a request; never returned by the API
    # (a probe can carry headers).
    proposed_criteria: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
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

    # No cascade delete: session_id uses ON DELETE SET NULL, so turns (runs) and their
    # events/file-changes survive deletion of the grouping session.
    runs: Mapped[list["AgentRun"]] = relationship(back_populates="session")


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('thinking', 'executing', 'completed', 'error', 'stopped')",
            name="ck_agent_runs_status",
        ),
        # Plan 11 B3; Track C widens it by this name.
        CheckConstraint(
            "role in ('developer', 'devops', 'qa', 'reviewer', 'architect')",
            name="ck_agent_runs_role",
        ),
        Index("ix_agent_runs_workspace_id", "workspace_id"),
        Index("ix_agent_runs_user_id", "user_id"),
        Index("ix_agent_runs_status", "status"),
        Index("ix_agent_runs_created_at", "started_at"),
        Index("ix_agent_runs_session_id", "session_id"),
        Index("ix_agent_runs_status_workspace_id", "status", "workspace_id"),
        # Retention scan (Epic 05): finished runs whose events are still there.
        Index(
            "ix_agent_runs_events_retention",
            "completed_at",
            postgresql_where=text("events_pruned_at IS NULL AND completed_at IS NOT NULL"),
        ),
        # One active run per workspace, enforced by Postgres so concurrent API replicas cannot
        # both start one (the in-process RunLock only serialises a single process).
        Index(
            "uq_agent_runs_one_active_per_workspace",
            "workspace_id",
            unique=True,
            postgresql_where=text("status IN ('thinking', 'executing')"),
        ),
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
    worktree_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspace_worktrees.id", ondelete="SET NULL"),
        nullable=True,
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="thinking")
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    tokens_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Stable code for why the run ended in `error` (e.g. "interrupted_by_restart").
    error_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Where the agent's tools run (a worktree or spec-worktree path).
    working_dir: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Plan 11 B3: what the run is for (services/agent_roles.py). "devops" = a setup run, whose
    # commands run raw in the sandbox shell. The run task reads it from the row.
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="developer", server_default="developer"
    )
    # Plan 12 C2: whether this run may leave a request for another role (request_help). Decided
    # when the run is created, by who starts it; it can only withhold a tool the profile grants.
    allow_requests: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # The six queue/ownership columns of Epics 02 and 04 are unmapped since Plan 13 step D2;
    # Track A's contract migration drops them.
    # Set when retention deleted this run's events; the run row and its totals are kept.
    events_pruned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Correlation (Epic 09): the request id and W3C traceparent of the request that created
    # the run. The job payload carries only the run id, so the worker reads these off the row.
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    traceparent: Mapped[str | None] = mapped_column(String(64), nullable=True)

    session: Mapped["AgentSession | None"] = relationship(back_populates="runs")
    events: Mapped[list["AgentEvent"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    file_changes: Mapped[list["AgentFileChange"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AgentEvent(Base):
    __tablename__ = "agent_events"
    __table_args__ = (
        CheckConstraint(
            "event_type in ('status', 'output_text', 'tool_call', 'tool_result', 'error')",
            name="ck_agent_events_event_type",
        ),
        Index("ix_agent_events_created_at", "created_at"),
        Index("ix_agent_events_tool_call_id", "tool_call_id"),
        # Backfill-then-tail: a run's events in stream order, from a high-water mark on. Its
        # leading column also serves every by-run lookup and the run FK's cascade delete.
        Index("ix_agent_events_run_created_id", "agent_run_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    run: Mapped[AgentRun] = relationship(back_populates="events")


class AgentFileChange(Base):
    __tablename__ = "agent_file_changes"
    __table_args__ = (
        CheckConstraint(
            "status in ('created', 'modified', 'deleted', 'renamed')",
            name="ck_agent_file_changes_status",
        ),
        Index("ix_agent_file_changes_agent_run_id", "agent_run_id"),
        Index("ix_agent_file_changes_tool_call_id", "tool_call_id"),
        Index("ix_agent_file_changes_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_call_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    run: Mapped[AgentRun] = relationship(back_populates="file_changes")
