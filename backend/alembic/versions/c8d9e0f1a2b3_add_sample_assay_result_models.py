"""Add sample and assay result models.

Revision ID: c8d9e0f1a2b3
Revises: b7c2d1e9a4f6
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "c8d9e0f1a2b3"
down_revision = "b7c2d1e9a4f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create sample and assay result read-model tables."""
    op.create_table(
        "samples",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("data_source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sample_code", sa.String(length=100), nullable=False),
        sa.Column("sample_name", sa.String(length=255), nullable=True),
        sa.Column("sample_time_hours", sa.Float(), nullable=True),
        sa.Column("sample_ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sample_ts_raw", sa.String(length=100), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column(
            "time_source",
            sa.String(length=20),
            nullable=False,
            server_default="manual",
        ),
        sa.Column("source_type", sa.String(length=50), nullable=True),
        sa.Column("run_event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("phase_label", sa.String(length=100), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=False),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=False),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_event_id"], ["run_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "sample_code", name="uq_samples_run_code"),
    )
    op.create_index("idx_samples_data_source_id", "samples", ["data_source_id"], unique=False)
    op.create_index(
        "idx_samples_run_time",
        "samples",
        ["run_id", "sample_time_hours"],
        unique=False,
    )

    op.create_table(
        "assay_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("sample_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("data_source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("measurement_type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("measurement_type_version", sa.Integer(), nullable=True),
        sa.Column("unit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("measurement_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("value_numeric", sa.Float(), nullable=True),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("method", sa.String(length=100), nullable=True),
        sa.Column("preparation", sa.Text(), nullable=True),
        sa.Column("dilution_factor", sa.Float(), nullable=True),
        sa.Column("quality", sa.String(length=20), nullable=False, server_default="good"),
        sa.Column("validation_flags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=False),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=False),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "quality IN ('good','suspect','bad')",
            name="chk_assay_results_quality",
        ),
        sa.CheckConstraint(
            "fermplot_validation_flags_are_valid(validation_flags)",
            name="chk_assay_results_validation_flags",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["measurement_id"], ["measurements.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["measurement_type_id"], ["measurement_types.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sample_id"], ["samples.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["unit_id"], ["units.id"]),
    )
    op.create_index(
        "idx_assay_results_measurement_id",
        "assay_results",
        ["measurement_id"],
        unique=False,
    )
    op.create_index(
        "idx_assay_results_run_type",
        "assay_results",
        ["run_id", "measurement_type_id"],
        unique=False,
    )
    op.create_index(
        "idx_assay_results_sample_id",
        "assay_results",
        ["sample_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop sample and assay result tables."""
    op.drop_index("idx_assay_results_sample_id", table_name="assay_results")
    op.drop_index("idx_assay_results_run_type", table_name="assay_results")
    op.drop_index("idx_assay_results_measurement_id", table_name="assay_results")
    op.drop_table("assay_results")
    op.drop_index("idx_samples_run_time", table_name="samples")
    op.drop_index("idx_samples_data_source_id", table_name="samples")
    op.drop_table("samples")
