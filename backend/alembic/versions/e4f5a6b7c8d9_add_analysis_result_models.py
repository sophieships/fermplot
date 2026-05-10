"""Add analysis run and result models.

Revision ID: e4f5a6b7c8d9
Revises: d9e1a2b3c4f5
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "e4f5a6b7c8d9"
down_revision = "d9e1a2b3c4f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create persisted analysis execution and result tables."""
    op.create_table(
        "analysis_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("uploaded_file_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("analysis_type", sa.String(length=50), nullable=False),
        sa.Column("method_version", sa.String(length=100), nullable=False),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("input_query", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "input_measurement_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("quality_filter", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "selected_variables",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="completed"),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_file_id"],
            ["uploaded_files.id"],
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "idx_analysis_runs_created_at",
        "analysis_runs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "idx_analysis_runs_run_id",
        "analysis_runs",
        ["run_id"],
        unique=False,
    )
    op.create_index(
        "idx_analysis_runs_uploaded_file_id",
        "analysis_runs",
        ["uploaded_file_id"],
        unique=False,
    )

    op.create_table(
        "analysis_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("analysis_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("result_type", sa.String(length=50), nullable=False),
        sa.Column("measurement_type_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("variable_code", sa.String(length=100), nullable=True),
        sa.Column("variable_display_name", sa.String(length=255), nullable=True),
        sa.Column("scalar_outputs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("series_outputs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("window_outputs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["measurement_type_id"],
            ["measurement_types.id"],
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "idx_analysis_results_run_id",
        "analysis_results",
        ["analysis_run_id"],
        unique=False,
    )
    op.create_index(
        "idx_analysis_results_type",
        "analysis_results",
        ["result_type"],
        unique=False,
    )


def downgrade() -> None:
    """Drop persisted analysis execution and result tables."""
    op.drop_index("idx_analysis_results_type", table_name="analysis_results")
    op.drop_index("idx_analysis_results_run_id", table_name="analysis_results")
    op.drop_table("analysis_results")
    op.drop_index("idx_analysis_runs_uploaded_file_id", table_name="analysis_runs")
    op.drop_index("idx_analysis_runs_run_id", table_name="analysis_runs")
    op.drop_index("idx_analysis_runs_created_at", table_name="analysis_runs")
    op.drop_table("analysis_runs")
