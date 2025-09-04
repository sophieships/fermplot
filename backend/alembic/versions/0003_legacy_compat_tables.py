"""legacy compatibility tables for uploads and fallback

Revision ID: 0003
Revises: 0002
Create Date: 2025-09-04 00:00:02
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # uploaded_files table (legacy)
    op.create_table(
        'uploaded_files',
        sa.Column('id', sa.String(), primary_key=True),
        sa.Column('filename', sa.String(), nullable=False),
        sa.Column('upload_date', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('file_size', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(), nullable=False, server_default='processing'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('file_metadata', postgresql.JSONB, nullable=True),
    )

    # bioprocess_measurements table (legacy)
    op.create_table(
        'bioprocess_measurements',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('file_id', sa.String(), sa.ForeignKey('uploaded_files.id'), nullable=False),
        sa.Column('time_hours', sa.Float(), nullable=False),
        sa.Column('variable_name', sa.String(), nullable=False),
        sa.Column('variable_display_name', sa.String(), nullable=False),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(), nullable=True),
    )
    op.create_index('idx_file_time_var', 'bioprocess_measurements', ['file_id', 'time_hours', 'variable_name'])


def downgrade() -> None:
    op.drop_index('idx_file_time_var', table_name='bioprocess_measurements')
    op.drop_table('bioprocess_measurements')
    op.drop_table('uploaded_files')

