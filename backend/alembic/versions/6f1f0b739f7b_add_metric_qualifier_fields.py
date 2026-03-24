"""Add qualifier fields to measurement_types.

Revision ID: 6f1f0b739f7b
Revises: 3df859b3ee6e
Create Date: 2026-03-23 20:35:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "6f1f0b739f7b"
down_revision = "3df859b3ee6e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nullable qualifier columns used to distinguish metric semantics."""
    op.add_column("measurement_types", sa.Column("method", sa.String(length=100), nullable=True))
    op.add_column("measurement_types", sa.Column("basis", sa.String(length=100), nullable=True))
    op.add_column("measurement_types", sa.Column("wavelength", sa.Float(), nullable=True))
    op.add_column(
        "measurement_types",
        sa.Column("assay_type", sa.String(length=50), nullable=True),
    )


def downgrade() -> None:
    """Remove qualifier columns from measurement_types."""
    op.drop_column("measurement_types", "assay_type")
    op.drop_column("measurement_types", "wavelength")
    op.drop_column("measurement_types", "basis")
    op.drop_column("measurement_types", "method")
