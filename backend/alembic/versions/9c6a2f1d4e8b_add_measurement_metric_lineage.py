"""Add metric version lineage to measurement rows.

Revision ID: 9c6a2f1d4e8b
Revises: 5e31a2c4b8d9
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op


revision = "9c6a2f1d4e8b"
down_revision = "5e31a2c4b8d9"
branch_labels = None
depends_on = None


def _get_inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = _get_inspector()
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    """Add nullable metric-version lineage columns without backfilling history."""
    if not _has_column("measurements_normalized", "measurement_type_version"):
        op.add_column(
            "measurements_normalized",
            sa.Column("measurement_type_version", sa.Integer(), nullable=True),
        )

    if not _has_column("measurements", "measurement_type_version"):
        op.add_column(
            "measurements",
            sa.Column("measurement_type_version", sa.Integer(), nullable=True),
        )


def downgrade() -> None:
    """Remove metric-version lineage columns."""
    if _has_column("measurements", "measurement_type_version"):
        op.drop_column("measurements", "measurement_type_version")

    if _has_column("measurements_normalized", "measurement_type_version"):
        op.drop_column("measurements_normalized", "measurement_type_version")
