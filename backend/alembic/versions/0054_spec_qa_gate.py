"""spec kit: a QA gate between ``tasks`` and ``implement``

Plan 12 C4b. With ``workspaces.qa_before_implement`` on, approving ``tasks`` starts a ``qa``
run that proposes API probes for the workflow (``spec_workflows.qa_probes``); a person approves
them before ``implement`` may run. ``qa_status`` is ``none|running|proposed|approved``,
``qa_agent_run_id`` names the QA run, ``qa_note`` says why a QA run left nothing. The option
is off for every existing workspace and every existing workflow is ``none``. Additive only.

Revision ID: 0054_spec_qa_gate
Revises: 0053_session_proposed_criteria
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0054_spec_qa_gate"
down_revision: str | None = "0053_session_proposed_criteria"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "qa_before_implement", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column(
        "spec_workflows",
        sa.Column("qa_probes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "spec_workflows",
        sa.Column("qa_status", sa.String(16), nullable=False, server_default="none"),
    )
    op.add_column(
        "spec_workflows",
        sa.Column(
            "qa_agent_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_runs.id",
                name="fk_spec_workflows_qa_agent_run_id_agent_runs",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.add_column("spec_workflows", sa.Column("qa_note", sa.Text(), nullable=True))
    op.create_index("ix_spec_workflows_qa_agent_run_id", "spec_workflows", ["qa_agent_run_id"])
    # contract: not a tightening -- ck_spec_workflows_qa_status is on a new column whose server
    # default 'none' it accepts; nothing stored or written by the previous release is refused.
    op.create_check_constraint(
        "ck_spec_workflows_qa_status",
        "spec_workflows",
        "qa_status in ('none', 'running', 'proposed', 'approved')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_spec_workflows_qa_status", "spec_workflows", type_="check")
    op.drop_index("ix_spec_workflows_qa_agent_run_id", table_name="spec_workflows")
    op.drop_column("spec_workflows", "qa_note")
    op.drop_column("spec_workflows", "qa_agent_run_id")
    op.drop_column("spec_workflows", "qa_status")
    op.drop_column("spec_workflows", "qa_probes")
    op.drop_column("workspaces", "qa_before_implement")
