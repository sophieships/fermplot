"""Seed the internal response identity and constrain its authority.

Alpha needs no corpus reload. Downgrade is available before the identity leaves
receipts or audit evidence.
"""

import sqlalchemy as sa

from alembic import op

revision = "system_identity_20261205_01"
down_revision = "analysis_plan_20261205_01"
branch_labels = None
depends_on = None

_SYSTEM_ID = "30ab43e6-84bc-4da0-bab7-6747892b83bb"
_SYSTEM_OPERATION = "experiment.responses.system_refresh"
_JOB_AUTHORITY = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
_SYSTEM_JOB_AUTHORITY = (
    f"(principal_id <> '{_SYSTEM_ID}' AND ({_JOB_AUTHORITY})) OR "
    f"(principal_id = '{_SYSTEM_ID}' AND credential_kind = 'system' "
    "AND principal_type = 'service' AND kind = 'response' AND receipt_id IS NOT NULL "
    "AND session_id IS NULL AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
_ACTIONS = "'create', 'update', 'delete', 'review', 'upload', 'ingest', 'verify'"
_TARGETS = (
    "'access_request', 'artifact', 'artifact_request', 'assay_result', 'board', "
    "'curation_action', 'data_source', 'delegated_credential', 'experiment', 'ingestion_job', "
    "'measurement', 'metric', 'metric_quality_rules', 'metric_mapping', 'organism', "
    "'pilot_catalogue_plan', 'process_phase', 'report_publication', 'response_job', "
    "'retained_storage', 'run', 'run_event', 'run_calibration', 'run_solution', "
    "'run_solution_addition', 'run_volume_source', 'sample', 'scientific_rate_unit', "
    "'source_profile', 'species', 'system_setting', 'unit', 'upload', 'user'"
)


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, expression)


def _batch_selection(admission_kinds: str) -> None:
    _replace_check(
        "response_job_batches",
        "chk_response_job_batches_selection",
        "cardinality(run_ids) BETWEEN 1 AND 512 "
        "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
        f"AND admission_kind IN ({admission_kinds}) "
        "AND job_count BETWEEN 0 AND 6144 "
        "AND job_count <= cardinality(run_ids) * cardinality(spec_version_ids)",
    )


def _audit_vocabulary(actions: str, targets: str) -> None:
    _replace_check("audit_logs", "audit_logs_action_check", f"action IN ({actions})")
    _replace_check("audit_logs", "audit_logs_target_type_check", f"target_type IN ({targets})")


def upgrade() -> None:
    """Install the system identity and bound its use in each affected table."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "service_principals",
        sa.Column("kind", sa.String(11), nullable=False, server_default="integration"),
    )
    op.alter_column("service_principals", "api_key_hash", nullable=True)
    op.create_check_constraint(
        "chk_service_principals_kind_key",
        "service_principals",
        f"(id = '{_SYSTEM_ID}' AND kind = 'system' AND api_key_hash IS NULL) OR "
        f"(id <> '{_SYSTEM_ID}' AND kind = 'integration' AND api_key_hash IS NOT NULL)",
    )
    op.create_check_constraint(
        "chk_workspace_memberships_no_system",
        "workspace_memberships",
        f"service_principal_id IS DISTINCT FROM '{_SYSTEM_ID}'::uuid "
        f"AND user_id IS DISTINCT FROM '{_SYSTEM_ID}'::uuid",
    )
    op.create_check_constraint(
        "chk_service_principal_roles_no_system",
        "service_principal_roles",
        f"service_principal_id <> '{_SYSTEM_ID}'",
    )
    op.create_check_constraint(
        "chk_command_receipts_system_scope",
        "command_receipts",
        f"(principal_id = '{_SYSTEM_ID}') = (operation = '{_SYSTEM_OPERATION}') "
        f"AND (principal_id <> '{_SYSTEM_ID}' OR principal_type = 'service')",
    )
    _replace_check("jobs", "chk_jobs_authority", _SYSTEM_JOB_AUTHORITY)
    _batch_selection("'recompute', 'refresh', 'system'")
    op.create_check_constraint(
        "chk_response_job_batches_system_principal",
        "response_job_batches",
        f"(admission_kind = 'system') = (principal_id = '{_SYSTEM_ID}')",
    )
    _audit_vocabulary(f"{_ACTIONS}, 'refuse'", f"{_TARGETS}, 'system_command'")
    op.execute(
        f"INSERT INTO service_principals (id, name, kind) VALUES ('{_SYSTEM_ID}', 'system', 'system')"
    )


def downgrade() -> None:
    """Remove an unused system identity and restore integration-only authority."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM audit_logs WHERE principal_id = '{_SYSTEM_ID}')
                OR EXISTS (SELECT 1 FROM command_receipts WHERE principal_id = '{_SYSTEM_ID}') THEN
                RAISE EXCEPTION 'system identity has retained evidence';
            END IF;
        END;
        $$
    """)
    op.execute(f"DELETE FROM service_principals WHERE id = '{_SYSTEM_ID}'")
    _audit_vocabulary(_ACTIONS, _TARGETS)
    op.drop_constraint(
        "chk_response_job_batches_system_principal", "response_job_batches", type_="check"
    )
    _batch_selection("'recompute', 'refresh'")
    _replace_check("jobs", "chk_jobs_authority", _JOB_AUTHORITY)
    op.drop_constraint("chk_command_receipts_system_scope", "command_receipts", type_="check")
    op.drop_constraint(
        "chk_workspace_memberships_no_system", "workspace_memberships", type_="check"
    )
    op.drop_constraint(
        "chk_service_principal_roles_no_system", "service_principal_roles", type_="check"
    )
    op.drop_constraint("chk_service_principals_kind_key", "service_principals", type_="check")
    op.alter_column("service_principals", "api_key_hash", nullable=False)
    op.drop_column("service_principals", "kind")
