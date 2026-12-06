"""spec phases: the conversation an implement run belongs to

Plan 12 C8. A Spec Kit ``implement`` run now runs in a session of its own, so it can ask
another role (``request_help``) and be continued with the answer. ``spec_phases.session_id``
names that session: the phase's runs, its requests and its totals are found through it. NULL for
every other phase and every implement run before C8. Additive only.

Revision ID: 0057_spec_phase_session
Revises: 0056_agent_request_decision
Create Date: 2026-12-06 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0057_spec_phase_session"
down_revision: str | None = "0056_agent_request_decision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "spec_phases",
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_sessions.id",
                name="fk_spec_phases_session_id",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index("ix_spec_phases_session_id", "spec_phases", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_spec_phases_session_id", table_name="spec_phases")
    op.drop_column("spec_phases", "session_id")
