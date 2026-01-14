"""Add metric library fields and tables.

Revision ID: 0003
Revises: 0002
Create Date: 2026-01-13 00:00:01

Adds new columns to measurement_types for metric library features,
metric_hierarchies junction table for parent-child relationships,
and run_metrics table for scalar (non-timeseries) metrics.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply metric library schema changes."""
    # Add new columns to measurement_types
    op.add_column(
        'measurement_types',
        sa.Column('alternative_names', postgresql.JSONB, nullable=True)
    )
    op.add_column(
        'measurement_types',
        sa.Column('molar_mass', sa.Float, nullable=True)
    )
    op.add_column(
        'measurement_types',
        sa.Column('is_timeseries', sa.Boolean, nullable=False, server_default='true')
    )
    op.add_column(
        'measurement_types',
        sa.Column('measurement_category', sa.String(50), nullable=True)
    )
    op.add_column(
        'measurement_types',
        sa.Column('is_active', sa.Boolean, nullable=False, server_default='true')
    )
    op.add_column(
        'measurement_types',
        sa.Column('is_reviewed', sa.Boolean, nullable=False, server_default='true')
    )

    # Create index on alternative_names for fuzzy matching
    op.create_index(
        'idx_measurement_types_alt_names',
        'measurement_types',
        ['alternative_names'],
        postgresql_using='gin'
    )

    # Create index for soft delete and review filtering
    op.create_index(
        'idx_measurement_types_active_reviewed',
        'measurement_types',
        ['is_active', 'is_reviewed']
    )

    # Create metric_hierarchies junction table
    op.create_table(
        'metric_hierarchies',
        sa.Column(
            'parent_metric_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('measurement_types.id', ondelete='CASCADE'),
            primary_key=True
        ),
        sa.Column(
            'child_metric_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('measurement_types.id', ondelete='CASCADE'),
            primary_key=True
        ),
        sa.Column('priority', sa.Integer, nullable=False, server_default='0'),
    )
    op.create_index(
        'idx_metric_hierarchies_child',
        'metric_hierarchies',
        ['child_metric_id']
    )
    op.create_check_constraint(
        'ck_metric_hierarchies_no_self_ref',
        'metric_hierarchies',
        'parent_metric_id != child_metric_id'
    )

    # Create run_metrics table for scalar metrics
    op.create_table(
        'run_metrics',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()')
        ),
        sa.Column(
            'file_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('uploaded_files.id', ondelete='CASCADE'),
            nullable=False
        ),
        sa.Column(
            'measurement_type_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('measurement_types.id', ondelete='CASCADE'),
            nullable=False
        ),
        sa.Column('value_numeric', sa.Float, nullable=True),
        sa.Column('value_text', sa.Text, nullable=True),
        sa.Column('value_json', postgresql.JSONB, nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP')
        ),
    )
    op.create_index(
        'idx_run_metrics_file',
        'run_metrics',
        ['file_id']
    )
    op.create_index(
        'idx_run_metrics_type',
        'run_metrics',
        ['measurement_type_id']
    )


def downgrade() -> None:
    """Revert metric library schema changes."""
    # Drop run_metrics table
    op.drop_index('idx_run_metrics_type', table_name='run_metrics')
    op.drop_index('idx_run_metrics_file', table_name='run_metrics')
    op.drop_table('run_metrics')

    # Drop metric_hierarchies table
    op.drop_constraint('ck_metric_hierarchies_no_self_ref', 'metric_hierarchies')
    op.drop_index('idx_metric_hierarchies_child', table_name='metric_hierarchies')
    op.drop_table('metric_hierarchies')

    # Drop new indexes on measurement_types
    op.drop_index('idx_measurement_types_active_reviewed', table_name='measurement_types')
    op.drop_index('idx_measurement_types_alt_names', table_name='measurement_types')

    # Drop new columns from measurement_types
    op.drop_column('measurement_types', 'is_reviewed')
    op.drop_column('measurement_types', 'is_active')
    op.drop_column('measurement_types', 'measurement_category')
    op.drop_column('measurement_types', 'is_timeseries')
    op.drop_column('measurement_types', 'molar_mass')
    op.drop_column('measurement_types', 'alternative_names')
