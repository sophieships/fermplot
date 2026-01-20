"""Add time provenance fields to measurements table.

Revision ID: 0008
Revises: 0007b
Create Date: 2026-01-20 00:00:04

Adds time provenance fields to measurements for run-centric architecture:
- run_id: Link to parent run
- ts_utc: Absolute timestamp in UTC
- ts_raw: Original timestamp string from source
- time_source: Source of time data (controller, historian, export, manual, unknown)
- timezone: IANA timezone for this measurement
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0008'
down_revision = '0007b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add time provenance columns to measurements table."""
    # Add run_id column with FK to runs
    op.add_column(
        'measurements',
        sa.Column(
            'run_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('runs.id', ondelete='SET NULL'),
            nullable=True
        )
    )

    # Add ts_utc column for absolute timestamps
    op.add_column(
        'measurements',
        sa.Column('ts_utc', sa.TIMESTAMP(timezone=True), nullable=True)
    )

    # Add ts_raw column for original timestamp strings
    op.add_column(
        'measurements',
        sa.Column('ts_raw', sa.String(100), nullable=True)
    )

    # Add time_source column
    op.add_column(
        'measurements',
        sa.Column('time_source', sa.String(20), nullable=True, server_default='export')
    )

    # Add timezone column
    op.add_column(
        'measurements',
        sa.Column('timezone', sa.String(64), nullable=True)
    )

    # Create composite index for run-based time queries
    op.create_index(
        'idx_measurements_run_time',
        'measurements',
        ['run_id', sa.text('time_hours DESC')],
        postgresql_using='btree'
    )

    # Create index for ts_utc queries
    op.create_index(
        'idx_measurements_ts_utc',
        'measurements',
        ['ts_utc'],
        postgresql_using='btree'
    )


def downgrade() -> None:
    """Remove time provenance columns from measurements table."""
    # Drop indexes
    op.drop_index('idx_measurements_ts_utc', table_name='measurements')
    op.drop_index('idx_measurements_run_time', table_name='measurements')

    # Drop columns
    op.drop_column('measurements', 'timezone')
    op.drop_column('measurements', 'time_source')
    op.drop_column('measurements', 'ts_raw')
    op.drop_column('measurements', 'ts_utc')
    op.drop_column('measurements', 'run_id')
