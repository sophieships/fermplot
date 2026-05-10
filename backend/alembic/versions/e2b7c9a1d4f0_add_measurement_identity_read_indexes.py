"""Add indexes for metric-identity measurement reads.

Revision ID: e2b7c9a1d4f0
Revises: 9c6a2f1d4e8b
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op


revision = "e2b7c9a1d4f0"
down_revision = "9c6a2f1d4e8b"
branch_labels = None
depends_on = None


def _get_inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _has_index(table_name: str, index_name: str) -> bool:
    inspector = _get_inspector()
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def upgrade() -> None:
    """Add composite indexes for public run/file measurement reads."""
    if not _has_index("measurements", "idx_measurements_run_type_time"):
        op.create_index(
            "idx_measurements_run_type_time",
            "measurements",
            ["run_id", "measurement_type_id", sa.text("time_hours DESC")],
            unique=False,
        )

    if not _has_index("measurements", "idx_measurements_file_type_time"):
        op.create_index(
            "idx_measurements_file_type_time",
            "measurements",
            ["file_id", "measurement_type_id", sa.text("time_hours DESC")],
            unique=False,
        )


def downgrade() -> None:
    """Remove composite indexes for public run/file measurement reads."""
    if _has_index("measurements", "idx_measurements_file_type_time"):
        op.drop_index("idx_measurements_file_type_time", table_name="measurements")

    if _has_index("measurements", "idx_measurements_run_type_time"):
        op.drop_index("idx_measurements_run_type_time", table_name="measurements")
