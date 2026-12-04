"""agent run roles: qa, reviewer and architect join developer and devops

Plan 12 C1. ``ck_agent_runs_role`` is widened once for the whole track; ``architect`` gets its
value here and its profile in C7 (until then ``create_run`` refuses it).

Revision ID: 0050_agent_run_roles
Revises: 0049_drop_cut_feature_tables
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0050_agent_run_roles"
down_revision: str | None = "0049_drop_cut_feature_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_ROLES = "'developer', 'devops'"
NEW_ROLES = "'developer', 'devops', 'qa', 'reviewer', 'architect'"


def upgrade() -> None:
    # contract: not a tightening -- the CHECK is replaced by a strict superset of the old
    # roles, so nothing already stored or written by the previous release is refused.
    op.drop_constraint("ck_agent_runs_role", "agent_runs", type_="check")
    op.create_check_constraint("ck_agent_runs_role", "agent_runs", f"role in ({NEW_ROLES})")


def downgrade() -> None:
    # The old CHECK cannot hold a row of a new role, and a run's history is not deleted to make
    # it fit: such rows are relabelled as the developer runs they would have been before.
    op.execute("UPDATE agent_runs SET role = 'developer' WHERE role NOT IN ('developer', 'devops')")
    op.drop_constraint("ck_agent_runs_role", "agent_runs", type_="check")
    op.create_check_constraint("ck_agent_runs_role", "agent_runs", f"role in ({OLD_ROLES})")
