"""Admit unit and system-setting edits to the audit log.

Revision ID: admin_audit_targets_20261011_01
Revises: projected_instants_20261011_01
Create Date: 2026-10-11
"""

from alembic import op

revision = "admin_audit_targets_20261011_01"
down_revision = "projected_instants_20261011_01"
branch_labels = None
depends_on = None


PREVIOUS_TARGET_TYPES = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "derived_metric", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_export", "report_publication",
    "response_job", "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "screening_import", "upload", "user",
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def upgrade() -> None:
    """Add the unit and system-setting audit targets."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets((*PREVIOUS_TARGET_TYPES, "system_setting", "unit"))


def downgrade() -> None:
    """Restore the previous audit target list."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets(PREVIOUS_TARGET_TYPES)
