"""command proposed by: the setup run that proposed a registry command

Plan 11 B4. A setup (``role="devops"``) run records how to run the project through the
``register_command`` tool; each proposal is a disabled ``custom_commands`` row naming its run.
Expand-only: one nullable FK column (``ON DELETE SET NULL``) and its index.

Revision ID: 0047_command_proposed_by
Revises: 0046_agent_run_role
Create Date: 2026-12-03 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0047_command_proposed_by"
down_revision: str | None = "0046_agent_run_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "custom_commands",
        sa.Column(
            "proposed_by_agent_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "agent_runs.id",
                name="fk_custom_commands_proposed_by_agent_run_id_agent_runs",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_custom_commands_proposed_by_agent_run_id",
        "custom_commands",
        ["proposed_by_agent_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_custom_commands_proposed_by_agent_run_id", table_name="custom_commands")
    op.drop_column("custom_commands", "proposed_by_agent_run_id")
