"""Add evidence-backed indexes for workspace run discovery.

Revision ID: 0011_run_discovery_indexes
Revises: 0010_enforce_workspace_ownership
"""

from alembic import op

revision = "0011_run_discovery_indexes"
down_revision = "0010_enforce_workspace_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Replace the partial sort index and add selective discovery indexes."""
    op.drop_index("idx_runs_workspace_created", table_name="runs")
    op.execute(
        """
        CREATE INDEX idx_runs_workspace_created_id
        ON public.runs (workspace_id, created_at DESC, id DESC);

        CREATE INDEX idx_runs_workspace_status_created
        ON public.runs (workspace_id, status, created_at DESC, id DESC);

        CREATE INDEX idx_runs_workspace_seed
        ON public.runs (
            workspace_id,
            (
                CASE
                    WHEN jsonb_typeof(metadata -> 'seed') = 'number'
                         AND (metadata ->> 'seed') ~ '^-?[0-9]+$'
                         AND (metadata ->> 'seed')::numeric >= -9223372036854775808
                         AND (metadata ->> 'seed')::numeric <= 9223372036854775807
                    THEN (metadata ->> 'seed')::bigint
                    ELSE NULL
                END
            )
        );

        CREATE INDEX idx_runs_metadata_tags_gin
        ON public.runs
        USING gin ((metadata -> 'tags') jsonb_path_ops);
        """
    )


def downgrade() -> None:
    """Restore the prior workspace/created index."""
    op.execute(
        """
        DROP INDEX public.idx_runs_metadata_tags_gin;
        DROP INDEX public.idx_runs_workspace_seed;
        DROP INDEX public.idx_runs_workspace_status_created;
        DROP INDEX public.idx_runs_workspace_created_id;
        """
    )
    op.create_index(
        "idx_runs_workspace_created",
        "runs",
        ["workspace_id", "created_at"],
    )
