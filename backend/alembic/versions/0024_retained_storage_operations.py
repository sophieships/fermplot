"""Add the retained_storage audit target for capacity and allowance events.

Revision ID: storage_ops_20260905_01
Revises: response_jobs_20260905_01
Create Date: 2026-09-05

Only the audit target CHECK changes. Frozen 0022 evidence tables, capacity immutability,
the baseline and published graphs are untouched.
"""

from alembic import op

revision = "storage_ops_20260905_01"
down_revision = "response_jobs_20260905_01"
branch_labels = None
depends_on = None

TARGET_TYPES = (
    "access_request",
    "assay_result",
    "curation_action",
    "data_source",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_mapping",
    "metric_quality_rules",
    "pilot_catalogue_plan",
    "process_phase",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "upload",
    "user",
)
PREVIOUS_TARGET_TYPES = (
    "access_request",
    "assay_result",
    "curation_action",
    "data_source",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "pilot_catalogue_plan",
    "process_phase",
    "response_job",
    "run",
    "run_event",
    "sample",
    "upload",
    "user",
)


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def upgrade() -> None:
    """Admit retained_storage as an audit target."""
    _replace_audit_target_types(TARGET_TYPES)


def downgrade() -> None:
    """Restore the previous audit target set; existing retained_storage rows block this."""
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES)
