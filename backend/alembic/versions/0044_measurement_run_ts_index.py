"""Index measurements by run and absolute timestamp.

Without it, `max(ts_utc)` for one run is planned as a backward scan of
idx_measurements_ts_utc filtered on run_id, which reads the table from the newest
timestamp down (#1254). The index is built and dropped concurrently so that writes
to measurements continue during the build, and IF [NOT] EXISTS makes the revision
a no-op on a database where the index was already built by hand under this name.

Revision ID: run_ts_index_20261014_01
Revises: metric_sentence_case_20261014_01
Create Date: 2026-10-14
"""

from alembic import op

revision = "run_ts_index_20261014_01"
down_revision = "metric_sentence_case_20261014_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create idx_measurements_run_id_ts_utc outside the migration transaction."""
    with op.get_context().autocommit_block():
        op.create_index(
            "idx_measurements_run_id_ts_utc", "measurements", ["run_id", "ts_utc"],
            postgresql_concurrently=True, if_not_exists=True,
        )


def downgrade() -> None:
    """Drop idx_measurements_run_id_ts_utc outside the migration transaction."""
    with op.get_context().autocommit_block():
        op.drop_index(
            "idx_measurements_run_id_ts_utc", table_name="measurements",
            postgresql_concurrently=True, if_exists=True,
        )
