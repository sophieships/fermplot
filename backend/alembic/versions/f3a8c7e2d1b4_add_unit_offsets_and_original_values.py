"""Add unit offsets and normalized provenance fields.

Revision ID: f3a8c7e2d1b4
Revises: a96d4ca3a8f1
Create Date: 2026-03-24 10:20:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "f3a8c7e2d1b4"
down_revision = "a96d4ca3a8f1"
branch_labels = None
depends_on = None

ORIGINAL_UNIT_FK = "fk_measurements_normalized_original_unit_id_units"


def _get_inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = _get_inspector()
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def _has_foreign_key(table_name: str, constraint_name: str) -> bool:
    inspector = _get_inspector()
    return constraint_name in {
        foreign_key["name"] for foreign_key in inspector.get_foreign_keys(table_name)
    }


def upgrade() -> None:
    """Add offset-aware unit fields and original normalized provenance."""
    if not _has_column("units", "conversion_offset"):
        op.add_column(
            "units",
            sa.Column("conversion_offset", sa.Numeric(15, 6), nullable=True),
        )

    if not _has_column("measurements_normalized", "original_value"):
        op.add_column(
            "measurements_normalized",
            sa.Column("original_value", sa.Float(), nullable=True),
        )

    if not _has_column("measurements_normalized", "original_unit_id"):
        op.add_column(
            "measurements_normalized",
            sa.Column("original_unit_id", postgresql.UUID(as_uuid=True), nullable=True),
        )

    if (
        _has_column("measurements_normalized", "original_unit_id")
        and not _has_foreign_key("measurements_normalized", ORIGINAL_UNIT_FK)
    ):
        op.create_foreign_key(
            ORIGINAL_UNIT_FK,
            "measurements_normalized",
            "units",
            ["original_unit_id"],
            ["id"],
        )


def downgrade() -> None:
    """Remove offset-aware unit fields and original normalized provenance."""
    if _has_foreign_key("measurements_normalized", ORIGINAL_UNIT_FK):
        op.drop_constraint(
            ORIGINAL_UNIT_FK,
            "measurements_normalized",
            type_="foreignkey",
        )

    if _has_column("measurements_normalized", "original_unit_id"):
        op.drop_column("measurements_normalized", "original_unit_id")

    if _has_column("measurements_normalized", "original_value"):
        op.drop_column("measurements_normalized", "original_value")

    if _has_column("units", "conversion_offset"):
        op.drop_column("units", "conversion_offset")
