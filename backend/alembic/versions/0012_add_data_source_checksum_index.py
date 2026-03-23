"""Add partial unique index for run-scoped data source checksums.

Revision ID: 0012
Revises: b48bfe970d86
Create Date: 2026-03-23 00:00:00
"""

from alembic import op
import sqlalchemy as sa


revision = "0012"
down_revision = "b48bfe970d86"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Prevent duplicate run/checksum data sources while allowing null checksums."""
    op.create_index(
        "ix_data_sources_run_id_checksum",
        "data_sources",
        ["run_id", "checksum"],
        unique=True,
        postgresql_where=sa.text("checksum IS NOT NULL"),
    )


def downgrade() -> None:
    """Remove the partial unique run/checksum dedup index."""
    op.drop_index("ix_data_sources_run_id_checksum", table_name="data_sources")
