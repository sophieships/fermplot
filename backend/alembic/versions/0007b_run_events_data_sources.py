"""Add RunEvent and DataSource tables.

Revision ID: 0007b
Revises: 0007
Create Date: 2026-01-20 00:00:03

Completes domain model expansion with:
- RunEvent: Time-stamped events within a run
- DataSource: Tracks data origins (CSV uploads, API imports, etc.)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0007b'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create run_events and data_sources tables."""
    # Create run_events table
    op.create_table(
        'run_events',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()')
        ),
        sa.Column(
            'run_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('runs.id', ondelete='CASCADE'),
            nullable=False
        ),
        sa.Column('event_type', sa.String(50), nullable=False),
        sa.Column('event_ts_utc', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('event_ts_raw', sa.String(100), nullable=True),
        sa.Column('time_source', sa.String(20), nullable=False, server_default='export'),
        sa.Column('timezone', sa.String(64), nullable=True),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
        sa.Column('created_by', sa.String(255), nullable=True),
    )

    # Create data_sources table
    op.create_table(
        'data_sources',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()')
        ),
        sa.Column(
            'run_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('runs.id', ondelete='CASCADE'),
            nullable=False
        ),
        sa.Column(
            'uploaded_file_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('uploaded_files.id', ondelete='SET NULL'),
            nullable=True
        ),
        sa.Column('source_type', sa.String(50), nullable=False),
        sa.Column('source_name', sa.String(255), nullable=True),
        sa.Column('checksum', sa.String(64), nullable=True),
        sa.Column('ingested_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
    )

    # Create indexes
    op.create_index(
        'idx_run_events_run_id',
        'run_events',
        ['run_id'],
        postgresql_using='btree'
    )
    op.create_index(
        'idx_run_events_event_ts',
        'run_events',
        ['event_ts_utc'],
        postgresql_using='btree'
    )
    op.create_index(
        'idx_data_sources_run_id',
        'data_sources',
        ['run_id'],
        postgresql_using='btree'
    )

    # Grant permissions to fermplot_app role
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON run_events TO fermplot_app;")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON data_sources TO fermplot_app;")


def downgrade() -> None:
    """Drop run_events and data_sources tables."""
    # Revoke permissions
    op.execute("REVOKE ALL PRIVILEGES ON data_sources FROM fermplot_app;")
    op.execute("REVOKE ALL PRIVILEGES ON run_events FROM fermplot_app;")

    # Drop indexes
    op.drop_index('idx_data_sources_run_id', table_name='data_sources')
    op.drop_index('idx_run_events_event_ts', table_name='run_events')
    op.drop_index('idx_run_events_run_id', table_name='run_events')

    # Drop tables
    op.drop_table('data_sources')
    op.drop_table('run_events')
