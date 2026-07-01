"""Expand audit_logs.target_type CHECK for sample and assay_result.

Revision ID: 0005_audit_target_type_assay
Revises: 0004_audit_target_type_check
Create Date: 2026-07-01 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "0005_audit_target_type_assay"
down_revision = "0004_audit_target_type_check"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "audit_logs_target_type_check"
TABLE_NAME = "audit_logs"

# Snapshot of app.models.domain.TargetType after adding the offline-assay targets.
# Migrations must not import app enums (which drift from historical schema), so these
# literals are hardcoded and MUST equal the current enum members exactly.
TARGET_TYPE_VALUES = (
    "assay_result",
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
    "sample",
    "upload",
)

# Constraint state introduced by 0004 (before sample/assay_result existed).
PRIOR_TARGET_TYPE_VALUES = (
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


def _recreate_check_constraint(values: tuple[str, ...]) -> None:
    """Drop and recreate the target_type CHECK on the partitioned parent."""
    allowed = ", ".join(f"'{value}'" for value in values)
    op.drop_constraint(CONSTRAINT_NAME, TABLE_NAME, type_="check")
    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        f"target_type IN ({allowed})",
    )


def upgrade() -> None:
    """Widen the target_type CHECK to include sample and assay_result."""
    _recreate_check_constraint(TARGET_TYPE_VALUES)


def downgrade() -> None:
    """Restore the 0004 target_type CHECK without sample and assay_result."""
    _recreate_check_constraint(PRIOR_TARGET_TYPE_VALUES)
