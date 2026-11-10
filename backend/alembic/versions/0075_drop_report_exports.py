"""Drop report export: its request, attempt, file and worker tables and its audit target.

Every export request, attempt, stored HTML or PDF file and worker heartbeat is lost, with
the three guard functions and the ``report_export`` audit rows, which the narrowed audit
target check would otherwise refuse. Alpha holds none of these rows and needs no corpus
reload. Report publications and their audit rows are untouched.

The downgrade recreates the empty export schema exactly as revisions
``report_exports_20260906_01`` and ``report_publication_20260906_01`` left it, so older
revisions can still be reached; the dropped rows do not come back.

Revision ID: drop_report_exports_20261109_01
Revises: screening_running_20261108_01
Create Date: 2026-11-09
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "drop_report_exports_20261109_01"
down_revision = "screening_running_20261108_01"
branch_labels = None
depends_on = None

TARGET_TYPES = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "derived_metric", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "screening_import", "system_setting", "unit", "upload", "user",
)
PREVIOUS_TARGET_TYPES = tuple(sorted((*TARGET_TYPES, "report_export")))
TABLES = (
    "report_export_workers",
    "report_export_files",
    "report_export_attempts",
    "report_export_requests",
)
FUNCTIONS = (
    "fermplot_guard_report_export_file",
    "fermplot_guard_report_export_attempt",
    "fermplot_guard_report_export_request",
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def _export_revision():
    path = Path(__file__).with_name("0034_report_exports.py")
    spec = importlib.util.spec_from_file_location("report_exports_20260906_01", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    """Drop the export tables and guard functions, then narrow the audit targets."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(
        "report_export_requests_output_fkey", "report_export_requests", type_="foreignkey"
    )
    for table in TABLES:
        op.drop_table(table)
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{function}()")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'report_export'")
    _audit_targets(TARGET_TYPES)


def downgrade() -> None:
    """Recreate the empty export schema and readmit its audit target."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets(PREVIOUS_TARGET_TYPES)
    exports = _export_revision()
    exports._create_requests()
    exports._create_attempts()
    exports._create_files()
    exports._create_workers()
    op.create_foreign_key(
        "report_export_requests_publication_fkey",
        "report_export_requests",
        "report_publications",
        ["publication_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
