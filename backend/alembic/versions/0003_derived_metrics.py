"""Add versioned derived metrics.

Revision ID: 0003_derived_metrics
Revises: 0002_quality_rules
Create Date: 2026-05-18 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_derived_metrics"
down_revision = "0002_quality_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create derived_metrics materialization table."""
    op.create_table(
        "derived_metrics",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "analysis_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("analysis_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "analysis_result_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("analysis_results.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("result_type", sa.String(length=50), nullable=False),
        sa.Column(
            "measurement_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurement_types.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("variable_code", sa.String(length=100), nullable=True),
        sa.Column("variable_display_name", sa.String(length=255), nullable=True),
        sa.Column("method_version", sa.String(length=100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("lineage_hash", sa.String(length=64), nullable=False),
        sa.Column("value_numeric", sa.Float(), nullable=True),
        sa.Column("value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("quality_filter", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "input_measurement_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "stale",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "run_id",
            "result_type",
            "variable_code",
            "method_version",
            "version",
            name="uq_derived_metrics_version",
        ),
    )
    op.create_index(
        "idx_derived_metrics_run_created",
        "derived_metrics",
        ["run_id", "created_at"],
    )
    op.create_index(
        "idx_derived_metrics_latest_key",
        "derived_metrics",
        ["run_id", "result_type", "variable_code", "method_version", "version"],
    )


def downgrade() -> None:
    """Drop derived_metrics materialization table."""
    op.drop_index("idx_derived_metrics_latest_key", table_name="derived_metrics")
    op.drop_index("idx_derived_metrics_run_created", table_name="derived_metrics")
    op.drop_table("derived_metrics")
