"""Exempt projected instants from the curated duplicate-instant index.

Revision ID: projected_instants_20261011_01
Revises: catalogue_index_20261003_01
Create Date: 2026-10-11
"""

import sqlalchemy as sa
from alembic import op

revision = "projected_instants_20261011_01"
down_revision = "catalogue_index_20261003_01"
branch_labels = None
depends_on = None

_INDEX = "uq_measurements_generation_acquisition_metric_instant"
_COLUMNS = ["ingestion_job_id", "acquisition_id", "measurement_type_id", "ts_utc"]


def upgrade() -> None:
    """Narrow the index to instants a source supplied; every existing row stays valid."""
    op.drop_index(_INDEX, table_name="measurements")
    op.create_index(
        _INDEX, "measurements", _COLUMNS, unique=True,
        postgresql_where=sa.text(
            "ts_utc IS NOT NULL AND time_source IS DISTINCT FROM 'projected'"
        ),
    )


def downgrade() -> None:
    """Restore the index over every instant; it fails while projected duplicates exist."""
    op.drop_index(_INDEX, table_name="measurements")
    op.create_index(
        _INDEX, "measurements", _COLUMNS, unique=True,
        postgresql_where=sa.text("ts_utc IS NOT NULL"),
    )
