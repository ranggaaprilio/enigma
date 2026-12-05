"""verification: a reviewer run before the human gate

Plan 12 C5. With ``workspaces.review_before_gate`` on, a verification run goes
``observing -> reviewing -> review``: in ``reviewing`` one ``reviewer`` agent run
(``verification_runs.reviewer_run_id``) reads the diff and reports findings, stored as one
evidence row of kind ``review``. The option is off for every existing workspace. Additive only.

Revision ID: 0055_reviewer_gate
Revises: 0054_spec_qa_gate
Create Date: 2026-12-05 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0055_reviewer_gate"
down_revision: str | None = "0054_spec_qa_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_RUN_STATUSES = (
    "'planning', 'testing', 'fixing', 'observing', 'review', 'approved', 'rejected', 'error'"
)
NEW_RUN_STATUSES = (
    "'planning', 'testing', 'fixing', 'observing', 'reviewing', 'review', 'approved', "
    "'rejected', 'error'"
)
OLD_EVIDENCE_KINDS = "'test', 'observation', 'screenshot', 'fix', 'setup'"
NEW_EVIDENCE_KINDS = "'test', 'observation', 'screenshot', 'fix', 'setup', 'review'"


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "review_before_gate", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column(
        "verification_runs",
        sa.Column(
            "reviewer_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_runs.id",
                name="fk_verification_runs_reviewer_run_id_agent_runs",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_verification_runs_reviewer_run_id", "verification_runs", ["reviewer_run_id"]
    )
    # contract: widening only -- both CHECKs are replaced by a strict superset of the old
    # values; nothing already stored or written by the previous release is refused.
    op.drop_constraint("ck_verification_runs_status", "verification_runs", type_="check")
    op.create_check_constraint(
        "ck_verification_runs_status", "verification_runs", f"status in ({NEW_RUN_STATUSES})"
    )
    op.drop_constraint("ck_verification_evidence_kind", "verification_evidence", type_="check")
    op.create_check_constraint(
        "ck_verification_evidence_kind",
        "verification_evidence",
        f"kind in ({NEW_EVIDENCE_KINDS})",
    )


def downgrade() -> None:
    op.execute("DELETE FROM verification_evidence WHERE kind = 'review'")
    op.execute("UPDATE verification_runs SET status = 'error' WHERE status = 'reviewing'")
    op.drop_constraint("ck_verification_evidence_kind", "verification_evidence", type_="check")
    op.create_check_constraint(
        "ck_verification_evidence_kind",
        "verification_evidence",
        f"kind in ({OLD_EVIDENCE_KINDS})",
    )
    op.drop_constraint("ck_verification_runs_status", "verification_runs", type_="check")
    op.create_check_constraint(
        "ck_verification_runs_status", "verification_runs", f"status in ({OLD_RUN_STATUSES})"
    )
    op.drop_index("ix_verification_runs_reviewer_run_id", table_name="verification_runs")
    op.drop_column("verification_runs", "reviewer_run_id")
    op.drop_column("workspaces", "review_before_gate")
