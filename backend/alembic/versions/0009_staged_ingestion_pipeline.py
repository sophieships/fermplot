"""Add staged ingestion pipeline tables.

Revision ID: 0009
Revises: 0008
Create Date: 2026-01-26 00:00:00

Creates four new tables for the staged ingestion pipeline:
- ingestion_jobs: Track pipeline execution status per data source
- metric_mappings: Persist column-to-metric resolution decisions
- measurements_raw: Store raw parsed CSV data before resolution
- measurements_normalized: Store resolved and validated data before curation

Also adds a lineage column (normalized_measurement_id) to the measurements table.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create staged ingestion pipeline tables and lineage column."""
    # -- ingestion_jobs --
    op.create_table(
        "ingestion_jobs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            primary_key=True,
        ),
        sa.Column(
            "data_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("current_step", sa.String(20), nullable=True),
        sa.Column("step_details", postgresql.JSONB, nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("error_detail", postgresql.JSONB, nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index("idx_ingestion_jobs_ds", "ingestion_jobs", ["data_source_id"])
    op.create_index("idx_ingestion_jobs_status", "ingestion_jobs", ["status"])

    # -- metric_mappings --
    op.create_table(
        "metric_mappings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            primary_key=True,
        ),
        sa.Column(
            "data_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("column_name", sa.String(255), nullable=False),
        sa.Column(
            "measurement_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurement_types.id"),
            nullable=False,
        ),
        sa.Column(
            "unit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("units.id"), nullable=True
        ),
        sa.Column("resolution_method", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Float, nullable=False, server_default="0"),
        sa.Column("candidates_json", postgresql.JSONB, nullable=True),
        sa.Column("is_confirmed", sa.Boolean, nullable=False, server_default="false"),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("data_source_id", "column_name", name="uq_metric_mapping_ds_col"),
    )

    # -- measurements_raw --
    op.create_table(
        "measurements_raw",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            primary_key=True,
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "data_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("row_index", sa.Integer, nullable=False),
        sa.Column("column_name", sa.String(255), nullable=False),
        sa.Column("time_raw", sa.String(100), nullable=True),
        sa.Column("time_hours", sa.Float, nullable=True),
        sa.Column("ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("value_raw", sa.String(500), nullable=True),
        sa.Column("value_numeric", sa.Float, nullable=True),
        sa.Column("unit_raw", sa.String(50), nullable=True),
        sa.Column("raw_metadata", postgresql.JSONB, nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index("idx_raw_job_id", "measurements_raw", ["job_id"])
    op.create_index("idx_raw_data_source_id", "measurements_raw", ["data_source_id"])
    op.create_index(
        "idx_raw_ds_col_time", "measurements_raw", ["data_source_id", "column_name", "time_hours"]
    )

    # -- measurements_normalized --
    op.create_table(
        "measurements_normalized",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            primary_key=True,
        ),
        sa.Column(
            "raw_measurement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurements_raw.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "data_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "measurement_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurement_types.id"),
            nullable=False,
        ),
        sa.Column(
            "metric_mapping_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("metric_mappings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("time_hours", sa.Float, nullable=False),
        sa.Column("ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("ts_raw", sa.String(100), nullable=True),
        sa.Column("time_source", sa.String(20), nullable=False, server_default="export"),
        sa.Column("timezone", sa.String(64), nullable=True),
        sa.Column(
            "unit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("units.id"), nullable=True
        ),
        sa.Column("value_numeric", sa.Float, nullable=True),
        sa.Column("value_text", sa.Text, nullable=True),
        sa.Column("quality", sa.String(20), nullable=False, server_default="good"),
        sa.Column("validation_flags", postgresql.JSONB, nullable=True),
        sa.Column("norm_metadata", postgresql.JSONB, nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index("idx_norm_job_id", "measurements_normalized", ["job_id"])
    op.create_index("idx_norm_data_source_id", "measurements_normalized", ["data_source_id"])
    op.create_index("idx_norm_raw_id", "measurements_normalized", ["raw_measurement_id"])
    op.create_index(
        "idx_norm_type_time", "measurements_normalized", ["measurement_type_id", "time_hours"]
    )

    # -- lineage column on measurements --
    op.add_column(
        "measurements",
        sa.Column(
            "normalized_measurement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurements_normalized.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    # -- GRANT permissions to fermplot_app role --
    for table in (
        "ingestion_jobs",
        "metric_mappings",
        "measurements_raw",
        "measurements_normalized",
    ):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO fermplot_app")


def downgrade() -> None:
    """Drop staged ingestion pipeline tables and lineage column."""
    op.drop_column("measurements", "normalized_measurement_id")

    op.drop_index("idx_norm_type_time", table_name="measurements_normalized")
    op.drop_index("idx_norm_raw_id", table_name="measurements_normalized")
    op.drop_index("idx_norm_data_source_id", table_name="measurements_normalized")
    op.drop_index("idx_norm_job_id", table_name="measurements_normalized")
    op.drop_table("measurements_normalized")

    op.drop_index("idx_raw_ds_col_time", table_name="measurements_raw")
    op.drop_index("idx_raw_data_source_id", table_name="measurements_raw")
    op.drop_index("idx_raw_job_id", table_name="measurements_raw")
    op.drop_table("measurements_raw")

    op.drop_table("metric_mappings")

    op.drop_index("idx_ingestion_jobs_status", table_name="ingestion_jobs")
    op.drop_index("idx_ingestion_jobs_ds", table_name="ingestion_jobs")
    op.drop_table("ingestion_jobs")
