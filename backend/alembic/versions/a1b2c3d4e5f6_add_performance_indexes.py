"""Add performance indexes for bounded data reads.

Revision ID: a1b2c3d4e5f6
Revises: f6a7b8c9d0e1
Create Date: 2026-05-13 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op


revision = "a1b2c3d4e5f6"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def _get_inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _has_index(table_name: str, index_name: str) -> bool:
    inspector = _get_inspector()
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def upgrade() -> None:
    """Add indexes used by quality-filtered reads and raw source summaries."""
    if not _has_index("measurements", "idx_measurements_run_quality_time"):
        op.create_index(
            "idx_measurements_run_quality_time",
            "measurements",
            ["run_id", "quality", sa.text("time_hours DESC")],
            unique=False,
        )

    if not _has_index("measurements", "idx_measurements_normalized_measurement_id"):
        op.create_index(
            "idx_measurements_normalized_measurement_id",
            "measurements",
            ["normalized_measurement_id"],
            unique=False,
        )

    if not _has_index("measurements_raw", "idx_raw_ds_col_row"):
        op.create_index(
            "idx_raw_ds_col_row",
            "measurements_raw",
            ["data_source_id", "column_name", "row_index"],
            unique=False,
        )


def downgrade() -> None:
    """Remove performance indexes added for bounded reads."""
    if _has_index("measurements_raw", "idx_raw_ds_col_row"):
        op.drop_index("idx_raw_ds_col_row", table_name="measurements_raw")

    if _has_index("measurements", "idx_measurements_normalized_measurement_id"):
        op.drop_index(
            "idx_measurements_normalized_measurement_id",
            table_name="measurements",
        )

    if _has_index("measurements", "idx_measurements_run_quality_time"):
        op.drop_index("idx_measurements_run_quality_time", table_name="measurements")
