"""verification runs: why a run was approved without a person

Plan 12 C3. A setup proof started by an agent request is approved by Enigma when every
proposal is additive; ``verification_runs.auto_approved_reason`` records that (``additive``).
NULL for every run a person approved. Additive only.

Revision ID: 0052_verification_auto_approved
Revises: 0051_agent_requests
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0052_verification_auto_approved"
down_revision: str | None = "0051_agent_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "verification_runs", sa.Column("auto_approved_reason", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("verification_runs", "auto_approved_reason")
