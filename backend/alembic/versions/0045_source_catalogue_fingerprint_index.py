"""Index normalized catalogue fingerprints by data source.

The workspace catalogue-status read reaches normalized rows through the workspace's
data sources. With only the fingerprint index, stale rows of every workspace match the
range scan and are then filtered by workspace; with the source leading, each source is
probed for its own stale fingerprints. The index is built concurrently so that writes to
measurements_normalized continue during the build, and IF NOT EXISTS makes the revision a
no-op on a database where a valid index was already built by hand under this name.

Revision ID: source_fingerprint_index_20261014_01
Revises: run_ts_index_20261014_01
Create Date: 2026-10-14
"""

import sqlalchemy as sa
from alembic import op

revision = "source_fingerprint_index_20261014_01"
down_revision = "run_ts_index_20261014_01"
branch_labels = None
depends_on = None

_INDEX = "idx_norm_source_catalogue_fingerprint"
_FINGERPRINT = "((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint')"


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
            op.drop_index(
                _INDEX, table_name="measurements_normalized", postgresql_concurrently=True
            )
        op.create_index(
            _INDEX, "measurements_normalized", ["data_source_id", sa.text(_FINGERPRINT)],
            postgresql_where=sa.text(f"{_FINGERPRINT} IS NOT NULL"),
            postgresql_concurrently=True, if_not_exists=True,
        )


def downgrade() -> None:
    """Drop the index inside the migration transaction.

    A concurrent drop would commit on its own, so a later revision refusing its
    downgrade would leave this revision stamped without its index.
    """
    op.drop_index(_INDEX, table_name="measurements_normalized", if_exists=True)
