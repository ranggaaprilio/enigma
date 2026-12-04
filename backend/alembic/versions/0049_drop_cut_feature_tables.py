"""drop the tables and columns the lean cut and the single-team change left behind

Plan 10 A10, the one contract migration across the lean plans. Nothing has read or written
these objects since the code that owned them was removed (Plan 10 A2/A4/A6/A7, Plan 13 D2).
``downgrade()`` restores their structure, empty: take a ``./scripts/backup_db.sh`` dump first
if the rows matter.

Deploy this only after a build with all of those removals is the one running everywhere (API
and preview proxy): the migrate Job runs before the roll, so an older pod that still maps these
columns fails on every ``agent_runs`` / ``command_runs`` query until it is replaced. An
installation on ``v0.1.0`` or a queue-mode build must roll the code from ``main`` first.

# contract: comments -- comments were removed in Plan 10 A2
# contract: editor_sessions -- the embedded editor was removed in Plan 10 A4
# contract: workspaces.editor_alias (and uq_workspaces_editor_alias) -- Plan 10 A4
# contract: service_diagnostics -- preview diagnostics were removed in Plan 10 A6
# contract: workspace_preview_aliases -- preview aliases were removed in Plan 10 A7
# contract: workspaces.preview_alias_enabled -- Plan 10 A7
# contract: agent_runs / command_runs queue columns (enqueued_at, claimed_at, worker_id,
#   attempt, heartbeat_at, lease_expires_at) -- queue mode was removed in Plan 13 D1/D2

Revision ID: 0049_drop_cut_feature_tables
Revises: 0048_verification_run_kind
Create Date: 2026-12-04 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0049_drop_cut_feature_tables"
down_revision: str | None = "0048_verification_run_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CUT_TABLES = ("comments", "editor_sessions", "service_diagnostics", "workspace_preview_aliases")
RUN_TABLES = ("agent_runs", "command_runs")
QUEUE_COLUMNS = (
    "enqueued_at",
    "claimed_at",
    "worker_id",
    "attempt",
    "heartbeat_at",
    "lease_expires_at",
)

# The structure these tables had at 0048, as pg_dump reports it.
RECREATE_TABLES = (
    """
    CREATE TABLE comments (
        id uuid DEFAULT gen_random_uuid() NOT NULL,
        target_type character varying(32) NOT NULL,
        target_id uuid NOT NULL,
        user_id uuid NOT NULL,
        body text NOT NULL,
        resolved_at timestamp with time zone,
        resolved_by uuid,
        created_at timestamp with time zone DEFAULT now() NOT NULL,
        updated_at timestamp with time zone DEFAULT now() NOT NULL,
        CONSTRAINT comments_pkey PRIMARY KEY (id),
        CONSTRAINT ck_comments_target_type
            CHECK (target_type IN ('run', 'spec_phase', 'pr')),
        CONSTRAINT comments_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT comments_resolved_by_fkey
            FOREIGN KEY (resolved_by) REFERENCES users(id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_comments_target ON comments (target_type, target_id)",
    "CREATE INDEX ix_comments_user_id ON comments (user_id)",
    """
    CREATE TABLE editor_sessions (
        id uuid NOT NULL,
        workspace_id uuid NOT NULL,
        user_id uuid NOT NULL,
        url character varying(1024) NOT NULL,
        status character varying(32) NOT NULL,
        process_id integer,
        bind_host character varying(128) NOT NULL,
        bind_port integer NOT NULL,
        token_hash character varying(128),
        token_expires_at timestamp with time zone,
        started_at timestamp with time zone DEFAULT now() NOT NULL,
        last_active_at timestamp with time zone DEFAULT now() NOT NULL,
        worktree_id uuid,
        folder text,
        CONSTRAINT editor_sessions_pkey PRIMARY KEY (id),
        CONSTRAINT ck_editor_sessions_status
            CHECK (status IN ('active', 'stopped', 'error')),
        CONSTRAINT editor_sessions_workspace_id_fkey
            FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE,
        CONSTRAINT editor_sessions_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT fk_editor_sessions_worktree_id
            FOREIGN KEY (worktree_id) REFERENCES workspace_worktrees(id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_editor_sessions_workspace_id ON editor_sessions (workspace_id)",
    "CREATE INDEX ix_editor_sessions_user_id ON editor_sessions (user_id)",
    "CREATE INDEX ix_editor_sessions_status ON editor_sessions (status)",
    "CREATE INDEX ix_editor_sessions_last_active_at ON editor_sessions (last_active_at)",
    """
    CREATE TABLE service_diagnostics (
        id uuid DEFAULT gen_random_uuid() NOT NULL,
        workspace_id uuid NOT NULL,
        service_id uuid NOT NULL,
        preview_session_id uuid,
        kind character varying(32) NOT NULL,
        origin character varying(255) NOT NULL,
        request_method character varying(16),
        required_header character varying(128),
        request_path character varying(512),
        status_code integer,
        detail text,
        occurrences integer DEFAULT 1 NOT NULL,
        first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
        last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
        resolved_at timestamp with time zone,
        CONSTRAINT service_diagnostics_pkey PRIMARY KEY (id),
        CONSTRAINT uq_service_diagnostics_service_kind_origin
            UNIQUE (workspace_id, service_id, kind, origin),
        CONSTRAINT ck_service_diagnostics_kind
            CHECK (kind IN ('cors_missing_allow_origin', 'cors_preflight_rejected')),
        CONSTRAINT ck_service_diagnostics_occurrences CHECK (occurrences >= 1),
        CONSTRAINT ck_service_diagnostics_status_code
            CHECK (status_code IS NULL OR (status_code >= 100 AND status_code <= 599)),
        CONSTRAINT service_diagnostics_workspace_id_fkey
            FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE,
        CONSTRAINT service_diagnostics_service_id_fkey
            FOREIGN KEY (service_id) REFERENCES workspace_services(id) ON DELETE CASCADE,
        CONSTRAINT service_diagnostics_preview_session_id_fkey
            FOREIGN KEY (preview_session_id) REFERENCES preview_sessions(id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_service_diagnostics_workspace_id ON service_diagnostics (workspace_id)",
    "CREATE INDEX ix_service_diagnostics_service_id ON service_diagnostics (service_id)",
    "CREATE INDEX ix_service_diagnostics_last_seen_at ON service_diagnostics (last_seen_at)",
    "CREATE INDEX ix_service_diagnostics_unresolved "
    "ON service_diagnostics (workspace_id, last_seen_at) WHERE resolved_at IS NULL",
    r"""
    CREATE TABLE workspace_preview_aliases (
        id uuid DEFAULT gen_random_uuid() NOT NULL,
        workspace_id uuid NOT NULL,
        custom_command_id uuid,
        alias character varying(62) NOT NULL,
        enabled boolean DEFAULT true NOT NULL,
        created_at timestamp with time zone DEFAULT now() NOT NULL,
        updated_at timestamp with time zone DEFAULT now() NOT NULL,
        CONSTRAINT workspace_preview_aliases_pkey PRIMARY KEY (id),
        CONSTRAINT uq_workspace_preview_aliases_alias UNIQUE (alias),
        CONSTRAINT uq_workspace_preview_aliases_workspace_command
            UNIQUE (workspace_id, custom_command_id),
        CONSTRAINT ck_workspace_preview_aliases_alias_format
            CHECK (
                alias ~ '^[a-z0-9][a-z0-9-]{1,60}[a-z0-9]$'
                AND position('-' IN alias) > 0
                AND alias NOT LIKE 'xn--%'
                AND alias NOT LIKE '\_%'
            ),
        CONSTRAINT workspace_preview_aliases_workspace_id_fkey
            FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE,
        CONSTRAINT workspace_preview_aliases_custom_command_id_fkey
            FOREIGN KEY (custom_command_id) REFERENCES custom_commands(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_workspace_preview_aliases_workspace_id "
    "ON workspace_preview_aliases (workspace_id)",
    "CREATE INDEX ix_workspace_preview_aliases_custom_command_id "
    "ON workspace_preview_aliases (custom_command_id)",
    "CREATE UNIQUE INDEX uq_workspace_preview_aliases_builtin "
    "ON workspace_preview_aliases (workspace_id) WHERE custom_command_id IS NULL",
)


def upgrade() -> None:
    # Every drop is catalog-only, but each waits for an exclusive lock and blocks new queries on
    # its table while it waits. Fail fast on a long-running transaction; the run can be repeated.
    op.execute("SET LOCAL lock_timeout = '5s'")

    for table in CUT_TABLES:
        op.drop_table(table)

    op.drop_constraint("uq_workspaces_editor_alias", "workspaces", type_="unique")
    op.drop_column("workspaces", "editor_alias")
    op.drop_column("workspaces", "preview_alias_enabled")

    for table in RUN_TABLES:
        for column in QUEUE_COLUMNS:
            op.drop_column(table, column)


def downgrade() -> None:
    for table in RUN_TABLES:
        op.add_column(table, sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("worker_id", sa.String(length=128), nullable=True))
        op.add_column(
            table, sa.Column("attempt", sa.Integer(), nullable=False, server_default="0")
        )
        op.add_column(table, sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(
            table, sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.add_column(
        "workspaces",
        sa.Column(
            "preview_alias_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column("workspaces", sa.Column("editor_alias", sa.String(length=63), nullable=True))
    op.create_unique_constraint("uq_workspaces_editor_alias", "workspaces", ["editor_alias"])

    for statement in RECREATE_TABLES:
        op.execute(statement)
