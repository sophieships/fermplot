"""Allow ``export`` action and ``workspace`` target in audit log check constraints.

Alpha needs no corpus reload. Downgrade refuses while any ``export`` or ``workspace``
audit row exists.

Revision ID: audit_export_action_20261228
Revises: confirmations_20261221
"""

import sqlalchemy as sa
from alembic import op

revision = "audit_export_action_20261228"
down_revision = "confirmations_20261221"
branch_labels = None
depends_on = None

_PREVIOUS_ACTIONS = "'create', 'update', 'delete', 'review', 'upload', 'ingest', 'verify', 'refuse'"
_CURRENT_ACTIONS = f"{_PREVIOUS_ACTIONS}, 'export'"
_PREVIOUS_TARGETS = (
    "'access_request', 'artifact', 'artifact_request', 'assay_result', 'board', "
    "'curation_action', 'data_source', 'delegated_credential', 'experiment', 'ingestion_job', "
    "'measurement', 'metric', 'metric_quality_rules', 'metric_mapping', 'organism', "
    "'pilot_catalogue_plan', 'process_phase', 'report_publication', 'response_job', "
    "'retained_storage', 'run', 'run_event', 'run_calibration', 'run_solution', "
    "'run_solution_addition', 'run_volume_source', 'sample', 'scientific_rate_unit', "
    "'source_profile', 'species', 'system_command', 'system_setting', 'unit', 'upload', 'user', "
    "'run_gas_source', 'vessel'"
)
_CURRENT_TARGETS = f"{_PREVIOUS_TARGETS}, 'workspace'"


def upgrade() -> None:
    """Add ``export`` to ``audit_logs_action_check`` and ``workspace`` to ``audit_logs_target_type_check``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("audit_logs_action_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_action_check", "audit_logs", f"action IN ({_CURRENT_ACTIONS})"
    )
    op.drop_constraint("audit_logs_target_type_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_target_type_check", "audit_logs", f"target_type IN ({_CURRENT_TARGETS})"
    )


def downgrade() -> None:
    """Restore audit vocabulary checks when no ``export`` or ``workspace`` row exists."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS ("
            "SELECT 1 FROM audit_logs WHERE action = 'export' OR target_type = 'workspace'"
            ")"
        )
    ):
        raise RuntimeError(
            "Export or workspace audit rows cannot be represented by the previous schema."
        )
    op.drop_constraint("audit_logs_action_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_action_check", "audit_logs", f"action IN ({_PREVIOUS_ACTIONS})"
    )
    op.drop_constraint("audit_logs_target_type_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_target_type_check", "audit_logs", f"target_type IN ({_PREVIOUS_TARGETS})"
    )
