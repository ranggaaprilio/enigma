"""agent sessions: the checks another role wrote for this conversation's work

Plan 12 C4a. A QA run started by a request proposes API probes; they are kept on the asker's
conversation (``agent_sessions.proposed_criteria``: the probes plus the request and run that
wrote them) and used when that conversation's work is verified. NULL for every conversation
nobody wrote checks for. Additive only.

Revision ID: 0053_session_proposed_criteria
Revises: 0052_verification_auto_approved
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0053_session_proposed_criteria"
down_revision: str | None = "0052_verification_auto_approved"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_sessions",
        sa.Column("proposed_criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agent_sessions", "proposed_criteria")
