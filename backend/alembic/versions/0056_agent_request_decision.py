"""agent requests: the decision an architect run recorded

Plan 12 C7. A developer turn can ask the architect role a question; the architect answers with
one decision (``agent_requests.decision``: kind, title, decision, rationale and the run that
recorded it). A clarification inside a Spec Kit worktree is also appended to the feature's
``decisions.md``; a plan change is a proposal for a person and is never written there. NULL for
every request that is not an architect's. Additive only.

Revision ID: 0056_agent_request_decision
Revises: 0055_reviewer_gate
Create Date: 2026-12-05 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0056_agent_request_decision"
down_revision: str | None = "0055_reviewer_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_requests",
        sa.Column("decision", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agent_requests", "decision")
