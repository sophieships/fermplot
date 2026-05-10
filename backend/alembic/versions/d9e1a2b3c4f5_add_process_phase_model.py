"""Add process phase model.

Revision ID: d9e1a2b3c4f5
Revises: c8d9e0f1a2b3
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "d9e1a2b3c4f5"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create process phase interval table."""
    op.create_table(
        "process_phases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("phase_type", sa.String(length=50), nullable=False),
        sa.Column("start_event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("end_event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("start_ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("end_ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("start_time_hours", sa.Float(), nullable=True),
        sa.Column("end_time_hours", sa.Float(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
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
            "start_event_id IS NOT NULL OR start_ts_utc IS NOT NULL "
            "OR start_time_hours IS NOT NULL",
            name="chk_process_phases_start_anchor",
        ),
        sa.CheckConstraint(
            "end_ts_utc IS NULL OR start_ts_utc IS NULL OR end_ts_utc >= start_ts_utc",
            name="chk_process_phases_ts_order",
        ),
        sa.CheckConstraint(
            "end_time_hours IS NULL OR start_time_hours IS NULL "
            "OR end_time_hours >= start_time_hours",
            name="chk_process_phases_time_order",
        ),
        sa.ForeignKeyConstraint(["end_event_id"], ["run_events.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["start_event_id"], ["run_events.id"]),
    )
    op.create_index(
        "idx_process_phases_end_event_id",
        "process_phases",
        ["end_event_id"],
        unique=False,
    )
    op.create_index(
        "idx_process_phases_run_type",
        "process_phases",
        ["run_id", "phase_type"],
        unique=False,
    )
    op.create_index(
        "idx_process_phases_start_event_id",
        "process_phases",
        ["start_event_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop process phase interval table."""
    op.drop_index("idx_process_phases_start_event_id", table_name="process_phases")
    op.drop_index("idx_process_phases_run_type", table_name="process_phases")
    op.drop_index("idx_process_phases_end_event_id", table_name="process_phases")
    op.drop_table("process_phases")
