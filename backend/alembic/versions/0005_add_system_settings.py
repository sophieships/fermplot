"""Add system_settings table for application configuration.

Revision ID: 0005
Revises: 0004
Create Date: 2026-01-15 00:00:01

Adds system_settings table to store admin-configurable settings
like default timezone for data imports.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create system_settings table and seed default timezone."""
    op.create_table(
        'system_settings',
        sa.Column('key', sa.String(100), primary_key=True),
        sa.Column('value', postgresql.JSONB, nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column(
            'updated_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
    )

    # Seed default timezone setting
    op.execute("""
        INSERT INTO system_settings (key, value, description)
        VALUES (
            'default_timezone',
            '"UTC"',
            'Default timezone for data imports without timezone info'
        )
    """)


def downgrade() -> None:
    """Drop system_settings table."""
    op.drop_table('system_settings')
