"""agent run role: developer (every run so far) or devops (a setup run)

Plan 11 B3. ``agent_runs.role`` names what a run is for; ``services/agent_roles.py`` maps it to
the prompt preamble, command policy and timeout. Track C widens ``ck_agent_runs_role`` by name
(``qa``, ``reviewer``), which is why the column is ``role`` and not ``mode``.

Revision ID: 0046_agent_run_role
Revises: 0045_verify_agent_runs
Create Date: 2026-12-03 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0046_agent_run_role"
down_revision: str | None = "0045_verify_agent_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("role", sa.String(16), nullable=False, server_default="developer"),
    )
    # contract: not a tightening -- the column is new and every existing row gets the
    # server default 'developer', which the CHECK accepts; nothing already stored is refused.
    op.create_check_constraint(
        "ck_agent_runs_role", "agent_runs", "role in ('developer', 'devops')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_agent_runs_role", "agent_runs", type_="check")
    op.drop_column("agent_runs", "role")
