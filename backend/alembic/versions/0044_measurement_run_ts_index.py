"""Index measurements by run and absolute timestamp.

Without it, `max(ts_utc)` for one run is planned as a backward scan of
idx_measurements_ts_utc filtered on run_id, which reads the table from the newest
timestamp down (#1254). The index is built concurrently so that writes to measurements
continue during the build, and IF NOT EXISTS makes the revision a no-op on a database
where a valid index was already built by hand under this name.

Revision ID: run_ts_index_20261014_01
Revises: metric_sentence_case_20261014_01
Create Date: 2026-10-14
"""

import sqlalchemy as sa
from alembic import op

revision = "run_ts_index_20261014_01"
down_revision = "metric_sentence_case_20261014_01"
branch_labels = None
depends_on = None

_INDEX = "idx_measurements_run_id_ts_utc"


def upgrade() -> None:
    """Create the index outside the migration transaction, replacing an invalid leftover."""
    invalid = op.get_bind().execute(
        sa.text(
            "SELECT NOT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE c.relname = :name AND c.relnamespace = 'public'::regnamespace"
        ),
        {"name": _INDEX},
    ).scalar()
    with op.get_context().autocommit_block():
        # An interrupted concurrent build leaves an invalid index that IF NOT EXISTS would keep.
        if invalid:
            op.drop_index(_INDEX, table_name="measurements", postgresql_concurrently=True)
        op.create_index(
            _INDEX, "measurements", ["run_id", "ts_utc"],
            postgresql_concurrently=True, if_not_exists=True,
        )


def downgrade() -> None:
    """Drop the index inside the migration transaction.

    A concurrent drop would commit on its own, so a later revision refusing its
    downgrade would leave this revision stamped without its index.
    """
    op.drop_index(_INDEX, table_name="measurements", if_exists=True)
