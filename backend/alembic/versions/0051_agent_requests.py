"""agent requests: what one role asks of another, and which runs may ask

Plan 12 C2. ``agent_requests`` stores a request and its answer; ``agent_runs.allow_requests``
says whether a run may leave one (decided when the run is created). Additive only.

Revision ID: 0051_agent_requests
Revises: 0050_agent_run_roles
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0051_agent_requests"
down_revision: str | None = "0050_agent_run_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _run_reference(name: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("agent_runs.id", name=f"fk_agent_requests_{name}", ondelete="SET NULL"),
        nullable=True,
    )


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("allow_requests", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "agent_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "workspaces.id", name="fk_agent_requests_workspace_id", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_sessions.id", name="fk_agent_requests_session_id", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        _run_reference("from_run_id"),
        sa.Column("from_role", sa.String(16), nullable=False),
        sa.Column("to_role", sa.String(16), nullable=False),
        sa.Column("need", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("result", sa.Text(), nullable=True),
        _run_reference("handler_run_id"),
        _run_reference("answer_run_id"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('pending', 'running', 'fulfilled', 'refused', 'failed')",
            name="ck_agent_requests_status",
        ),
        sa.CheckConstraint("char_length(need) <= 2000", name="ck_agent_requests_need_length"),
        sa.CheckConstraint(
            "result IS NULL OR char_length(result) <= 4000",
            name="ck_agent_requests_result_length",
        ),
    )
    op.create_index(
        "ix_agent_requests_workspace_id_status", "agent_requests", ["workspace_id", "status"]
    )
    op.create_index("ix_agent_requests_session_id", "agent_requests", ["session_id"])
    # Roles run in turn: a workspace has at most one request nobody has finished with.
    # contract: not a tightening -- the unique index is on a table this migration creates, so
    # no row and no writer of the previous release exists for it to refuse.
    op.create_index(
        "uq_agent_requests_one_open_per_workspace",
        "agent_requests",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )


def downgrade() -> None:
    op.drop_table("agent_requests")
    op.drop_column("agent_runs", "allow_requests")
