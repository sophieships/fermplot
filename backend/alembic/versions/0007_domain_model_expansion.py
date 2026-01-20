"""Add Experiment and Run tables for run-centric architecture.

Revision ID: 0007
Revises: 0006
Create Date: 2026-01-20 00:00:02

Adds domain models for run-centric architecture:
- Experiment: High-level container for related runs
- Run: Central entity for a bioprocess execution
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create experiments and runs tables."""
    # Create experiments table
    op.create_table(
        'experiments',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()')
        ),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('objective', sa.Text, nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
        sa.Column(
            'updated_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
    )

    # Create runs table
    op.create_table(
        'runs',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()')
        ),
        sa.Column(
            'experiment_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('experiments.id', ondelete='SET NULL'),
            nullable=True
        ),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
        sa.Column('timezone', sa.String(64), nullable=True),
        sa.Column('run_start_ts_utc', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('run_end_ts_utc', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
        sa.Column(
            'updated_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
    )

    # Create indexes
    op.create_index(
        'idx_runs_experiment_id',
        'runs',
        ['experiment_id'],
        postgresql_using='btree'
    )
    op.create_index(
        'idx_runs_status',
        'runs',
        ['status'],
        postgresql_using='btree'
    )

    # Grant permissions to fermplot_app role
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON experiments TO fermplot_app;")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON runs TO fermplot_app;")


def downgrade() -> None:
    """Drop experiments and runs tables."""
    # Revoke permissions
    op.execute("REVOKE ALL PRIVILEGES ON runs FROM fermplot_app;")
    op.execute("REVOKE ALL PRIVILEGES ON experiments FROM fermplot_app;")

    # Drop indexes
    op.drop_index('idx_runs_status', table_name='runs')
    op.drop_index('idx_runs_experiment_id', table_name='runs')

    # Drop tables in reverse dependency order
    op.drop_table('runs')
    op.drop_table('experiments')
