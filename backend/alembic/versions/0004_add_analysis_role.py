"""Add analysis_role column to measurement_types.

Revision ID: 0004
Revises: 0003
Create Date: 2026-01-15 00:00:01

Adds analysis_role column to support database-driven analysis
instead of hardcoded variable name constants.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add analysis_role column to measurement_types."""
    op.add_column(
        'measurement_types',
        sa.Column('analysis_role', sa.String(20), nullable=True)
    )
    # Index for filtering by analysis role
    op.create_index(
        'idx_measurement_types_analysis_role',
        'measurement_types',
        ['analysis_role']
    )


def downgrade() -> None:
    """Remove analysis_role column from measurement_types."""
    op.drop_index('idx_measurement_types_analysis_role', table_name='measurement_types')
    op.drop_column('measurement_types', 'analysis_role')
