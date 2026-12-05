"""A request one agent role leaves for another (Plan 12 C2).

A bot that needs something outside its job does not do it: it leaves a request and its turn
ends. The orchestrator (C3) routes the request to the role that owns the need and brings the
answer back into the asker's conversation. Everything one bot said to another is a row here.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

AGENT_REQUEST_STATUSES = ("pending", "running", "fulfilled", "refused", "failed")
# A request nobody has finished with. Roles run in turn: one per workspace.
OPEN_AGENT_REQUEST_STATUSES = ("pending", "running")
NEED_MAX_CHARS = 2_000
RESULT_MAX_CHARS = 4_000


class AgentRequest(Base):
    __tablename__ = "agent_requests"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending', 'running', 'fulfilled', 'refused', 'failed')",
            name="ck_agent_requests_status",
        ),
        CheckConstraint("char_length(need) <= 2000", name="ck_agent_requests_need_length"),
        CheckConstraint(
            "result IS NULL OR char_length(result) <= 4000",
            name="ck_agent_requests_result_length",
        ),
        Index("ix_agent_requests_workspace_id_status", "workspace_id", "status"),
        Index("ix_agent_requests_session_id", "session_id"),
        Index(
            "uq_agent_requests_one_open_per_workspace",
            "workspace_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    # The asker's conversation: where the answer is delivered (C3).
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    from_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    from_role: Mapped[str] = mapped_column(String(16), nullable=False)
    to_role: Mapped[str] = mapped_column(String(16), nullable=False)
    need: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    handler_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    # The run that delivered the answer to the asker; C3 needs it to deliver exactly once.
    answer_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    # The architect's answer (C7): ``{kind, title, decision, rationale, agent_run_id}``. Written
    # once, by ``decision_log.record_decision`` only; an agent's text, so untrusted.
    decision: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
