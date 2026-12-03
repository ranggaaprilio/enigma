"""verification run kind: a change run (every run so far) or a setup proof

Plan 11 B5. ``verification_runs.kind`` is ``change`` or ``setup``; a setup proof names the
devops agent run whose command proposals it executes (``setup_agent_run_id``). Setup evidence
is a new evidence kind. ``source_agent_run_id`` (Plan 9) is not reused: it drives the fix-run
and supersede rules of change runs.

Revision ID: 0048_verification_run_kind
Revises: 0047_command_proposed_by
Create Date: 2026-12-03 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0048_verification_run_kind"
down_revision: str | None = "0047_command_proposed_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_EVIDENCE_KINDS = "'test', 'observation', 'screenshot', 'fix'"
NEW_EVIDENCE_KINDS = "'test', 'observation', 'screenshot', 'fix', 'setup'"


def upgrade() -> None:
    op.add_column(
        "verification_runs",
        sa.Column("kind", sa.String(16), nullable=False, server_default="change"),
    )
    op.add_column(
        "verification_runs",
        sa.Column(
            "setup_agent_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_runs.id",
                name="fk_verification_runs_setup_agent_run_id_agent_runs",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_verification_runs_setup_agent_run_id", "verification_runs", ["setup_agent_run_id"]
    )
    # contract: not a tightening -- ck_verification_runs_kind is on a new column whose server
    # default 'change' it accepts, and the evidence CHECK is widened to a strict superset of the
    # old kinds; nothing already stored or written by the previous release is refused.
    op.create_check_constraint(
        "ck_verification_runs_kind", "verification_runs", "kind in ('change', 'setup')"
    )
    op.drop_constraint("ck_verification_evidence_kind", "verification_evidence", type_="check")
    op.create_check_constraint(
        "ck_verification_evidence_kind", "verification_evidence", f"kind in ({NEW_EVIDENCE_KINDS})"
    )


def downgrade() -> None:
    op.execute("DELETE FROM verification_evidence WHERE kind = 'setup'")
    op.drop_constraint("ck_verification_evidence_kind", "verification_evidence", type_="check")
    op.create_check_constraint(
        "ck_verification_evidence_kind", "verification_evidence", f"kind in ({OLD_EVIDENCE_KINDS})"
    )
    op.drop_constraint("ck_verification_runs_kind", "verification_runs", type_="check")
    op.drop_index("ix_verification_runs_setup_agent_run_id", table_name="verification_runs")
    op.drop_column("verification_runs", "setup_agent_run_id")
    op.drop_column("verification_runs", "kind")
