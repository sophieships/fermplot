"""Index ``data_sources.source_profile_revision_id``.

A source profile read counts the data sources each of its revisions produced, and the
count scanned ``data_sources``. The index is built inside the migration transaction:
``data_sources`` holds 360 rows on alpha (read 2026-11-22), so its SHARE lock lasts
milliseconds. No row changes and alpha needs no corpus reload.

Revision ID: source_profile_idx_20261122_01
Revises: record_stamps_tz_20261122_01
Create Date: 2026-11-22
"""

from alembic import op

revision = "source_profile_idx_20261122_01"
down_revision = "record_stamps_tz_20261122_01"
branch_labels = None
depends_on = None

_INDEX = "idx_data_sources_source_profile_revision_id"


def upgrade() -> None:
    """Create the index the revision usage read scans."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_index(_INDEX, "data_sources", ["source_profile_revision_id"])


def downgrade() -> None:
    """Drop the index."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index(_INDEX, table_name="data_sources")
