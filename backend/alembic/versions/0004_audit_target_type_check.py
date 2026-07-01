"""Add audit_logs.target_type CHECK constraint mirroring TargetType.

Revision ID: 0004_audit_target_type_check
Revises: 0003_derived_metrics
Create Date: 2026-06-30 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "0004_audit_target_type_check"
down_revision = "0003_derived_metrics"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "audit_logs_target_type_check"
TABLE_NAME = "audit_logs"

# Snapshot of app.models.domain.TargetType at authoring time. Migrations must not
# import app enums (which can drift from historical schema), so these literals are
# hardcoded and MUST equal the enum members exactly.
TARGET_TYPE_VALUES = (
    "curation_action",
    "data_source",
    "derived_metric",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "process_phase",
    "run",
    "run_event",
    "upload",
)


def upgrade() -> None:
    """Constrain audit_logs.target_type to the known TargetType values.

    The constraint is added to the partitioned parent so PostgreSQL propagates it
    to every existing and future partition, matching audit_logs_action_check.
    """
    allowed = ", ".join(f"'{value}'" for value in TARGET_TYPE_VALUES)
    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        f"target_type IN ({allowed})",
    )


def downgrade() -> None:
    """Drop the audit_logs.target_type CHECK constraint."""
    op.drop_constraint(CONSTRAINT_NAME, TABLE_NAME, type_="check")
