"""Trusted pilot plan registration, response definitions, fenced response jobs and pointers.

Revision ID: response_jobs_20260905_01
Revises: retained_inputs_20260905_01
Create Date: 2026-09-05

The singleton ``active_pilot_catalogue_plan`` row is installed with no registration: it is
a control row, not an implicit approval. Nothing here seeds a plan, a response or a job.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

revision = "response_jobs_20260905_01"
down_revision = "retained_inputs_20260905_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_DIGEST = "~ '^[0-9a-f]{64}$'"
_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
_AUDIT_TARGET_TYPES = (
    "access_request", "assay_result", "curation_action", "data_source", "derived_metric",
    "experiment", "ingestion_job", "measurement", "metric", "metric_quality_rules",
    "metric_mapping", "pilot_catalogue_plan", "process_phase", "response_job", "run",
    "run_event", "sample", "upload", "user",
)


def _uuid_pk():
    return sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()"))


def _workspace_owner():
    return sa.Column(
        "workspace_id", _UUID, sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )


def _experiment_fk(table):
    return sa.ForeignKeyConstraint(
        ["experiment_id", "workspace_id"],
        ["experiments.id", "experiments.workspace_id"],
        name=f"{table}_experiment_id_fkey",
        ondelete="CASCADE",
    )


def _replace_audit_target_types(values):
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _pilot_plan_tables():
    op.create_table(
        "pilot_catalogue_registrations",
        _uuid_pk(),
        sa.Column("plan", JSONB, nullable=False),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("catalogue_digest", sa.String(64), nullable=False),
        sa.Column("catalogue_epoch", sa.BigInteger, nullable=False),
        sa.Column("reviewer", sa.String(255), nullable=False),
        sa.Column("reviewed_at", _TIME, nullable=False),
        sa.Column("operator_actor", sa.String(255), nullable=False),
        sa.Column("audit_log_id", sa.BigInteger, nullable=False),
        sa.Column("registered_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint("plan_digest", name="uq_pilot_catalogue_registrations_plan"),
        sa.CheckConstraint(
            f"plan_digest {_DIGEST} AND catalogue_digest {_DIGEST}",
            name="chk_pilot_catalogue_registrations_digests",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(plan) = 'object' AND octet_length(plan::text) <= 1048576",
            name="chk_pilot_catalogue_registrations_plan",
        ),
        sa.CheckConstraint("catalogue_epoch >= 0", name="chk_pilot_catalogue_registrations_epoch"),
    )
    op.create_table(
        "active_pilot_catalogue_plan",
        sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column(
            "registration_id",
            _UUID,
            sa.ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("control_revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("changed_at", _TIME, nullable=False, server_default=_NOW),
        sa.CheckConstraint("id = 1", name="chk_active_pilot_catalogue_plan_singleton"),
        sa.CheckConstraint(
            "control_revision >= 0", name="chk_active_pilot_catalogue_plan_revision"
        ),
    )
    op.execute("INSERT INTO active_pilot_catalogue_plan (id, registration_id) VALUES (1, NULL)")


def _response_definition_tables():
    op.create_table(
        "experiment_response_definitions",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("objective", sa.String(20), nullable=False),
        sa.Column("target_value", sa.Numeric, nullable=True),
        sa.Column("range_low", sa.Numeric, nullable=True),
        sa.Column("range_high", sa.Numeric, nullable=True),
        sa.Column("is_primary", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("retired_at", _TIME, nullable=True),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("updated_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_experiment_response_definitions_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            "objective IN ('descriptive', 'maximize', 'minimize', 'target', 'within_range')",
            name="chk_experiment_response_definitions_objective",
        ),
        sa.CheckConstraint(
            "char_length(btrim(label)) > 0", name="chk_experiment_response_definitions_label"
        ),
        sa.CheckConstraint("position > 0", name="chk_experiment_response_definitions_position"),
        sa.CheckConstraint(
            "(objective = 'target') = (target_value IS NOT NULL) AND "
            "(objective = 'within_range') = (range_low IS NOT NULL AND range_high IS NOT NULL) "
            "AND (objective = 'within_range' OR (range_low IS NULL AND range_high IS NULL))",
            name="chk_experiment_response_definitions_objective_values",
        ),
        sa.CheckConstraint(
            "(target_value IS NULL OR target_value <> 'NaN'::numeric) AND "
            "(range_low IS NULL OR range_low <> 'NaN'::numeric) AND "
            "(range_high IS NULL OR (range_high <> 'NaN'::numeric AND range_low <= range_high))",
            name="chk_experiment_response_definitions_finite",
        ),
        sa.CheckConstraint(
            "NOT is_primary OR retired_at IS NULL",
            name="chk_experiment_response_definitions_primary_active",
        ),
        _experiment_fk("experiment_response_definitions"),
    )
    op.create_index(
        "uq_experiment_response_definitions_active_label",
        "experiment_response_definitions",
        ["experiment_id", "label"],
        unique=True,
        postgresql_where=sa.text("retired_at IS NULL"),
    )
    op.create_index(
        "uq_experiment_response_definitions_primary",
        "experiment_response_definitions",
        ["experiment_id"],
        unique=True,
        postgresql_where=sa.text("is_primary AND retired_at IS NULL"),
    )
    op.create_index(
        "idx_experiment_response_definitions_experiment_position",
        "experiment_response_definitions",
        ["experiment_id", "position"],
    )
    op.create_table(
        "experiment_response_spec_versions",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("response_id", _UUID, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("spec", JSONB, nullable=False),
        sa.Column("spec_digest", sa.String(64), nullable=False),
        sa.Column("method", sa.String(30), nullable=False),
        sa.Column(
            "metric_id",
            _UUID,
            sa.ForeignKey("measurement_types.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "output_unit_id", _UUID, sa.ForeignKey("units.id", ondelete="RESTRICT"), nullable=True
        ),
        sa.Column(
            "output_dimensionless", sa.Boolean, nullable=False, server_default=sa.text("false")
        ),
        sa.Column("change_id", _UUID, nullable=False),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "response_id", "version", name="uq_experiment_response_spec_versions_version"
        ),
        sa.UniqueConstraint(
            "id", "response_id", "experiment_id", "workspace_id",
            name="uq_response_spec_versions_identity",
        ),
        sa.CheckConstraint("version > 0", name="chk_experiment_response_spec_versions_version"),
        sa.CheckConstraint(
            f"spec_digest {_DIGEST}", name="chk_experiment_response_spec_versions_digest"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(spec) = 'object' AND octet_length(spec::text) <= 65536",
            name="chk_experiment_response_spec_versions_spec",
        ),
        sa.CheckConstraint(
            "(output_unit_id IS NULL) = output_dimensionless",
            name="chk_experiment_response_spec_versions_output_identity",
        ),
        sa.ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_definitions.id",
                "experiment_response_definitions.experiment_id",
                "experiment_response_definitions.workspace_id",
            ],
            name="experiment_response_spec_versions_response_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_response_spec_versions_change_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


def _control_tables():
    op.create_table(
        "scientific_workspace_control",
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
    )
    op.create_table(
        "scientific_preparation_admissions",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("admitted_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("expires_at", _TIME, nullable=False),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.UniqueConstraint("token", name="uq_scientific_preparation_admissions_token"),
        sa.CheckConstraint(
            "expires_at > admitted_at AND (finished_at IS NULL OR finished_at >= admitted_at)",
            name="chk_scientific_preparation_admissions_times",
        ),
    )
    op.create_index(
        "idx_scientific_preparation_admissions_workspace",
        "scientific_preparation_admissions",
        ["workspace_id", "admitted_at"],
    )
    op.create_index(
        "idx_scientific_preparation_admissions_principal",
        "scientific_preparation_admissions",
        ["principal_id", "admitted_at"],
    )


def _job_tables():
    op.create_table(
        "response_job_batches",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("run_ids", ARRAY(_UUID), nullable=False),
        sa.Column("spec_version_ids", ARRAY(_UUID), nullable=False),
        sa.Column("job_count", sa.Integer, nullable=False),
        sa.Column("expected_record_revision", sa.BigInteger, nullable=False),
        sa.Column("expected_context_revision", sa.BigInteger, nullable=False),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_response_job_batches_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            "cardinality(run_ids) BETWEEN 1 AND 512 "
            "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
            "AND job_count = cardinality(run_ids) * cardinality(spec_version_ids) "
            "AND job_count <= 6144",
            name="chk_response_job_batches_selection",
        ),
        sa.CheckConstraint(
            "expected_record_revision >= 0 AND expected_context_revision >= 0",
            name="chk_response_job_batches_revisions",
        ),
        _experiment_fk("response_job_batches"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
            ],
            name="response_job_batches_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_response_job_batches_experiment_created",
        "response_job_batches",
        ["experiment_id", "created_at"],
    )
    op.create_table(
        "response_jobs",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("batch_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("response_id", _UUID, nullable=False),
        sa.Column("spec_version_id", _UUID, nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("method", sa.String(30), nullable=False),
        sa.Column("implementation_digest", sa.String(64), nullable=False),
        sa.Column("plan_registration_id", _UUID, nullable=False),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("state", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("failure_code", sa.String(40), nullable=True),
        sa.Column("attempt_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("analysis_run_id", _UUID, nullable=True),
        sa.Column("analysis_result_id", _UUID, nullable=True),
        sa.Column("control_revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_response_jobs_id_workspace"),
        sa.UniqueConstraint("batch_id", "run_id", "spec_version_id", name="uq_response_jobs_pair"),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="chk_response_jobs_state",
        ),
        sa.CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (analysis_run_id IS NOT NULL) "
            "AND (analysis_run_id IS NULL) = (analysis_result_id IS NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL)",
            name="chk_response_jobs_outcome",
        ),
        sa.CheckConstraint(
            "attempt_count BETWEEN 0 AND 3 AND control_revision >= 0 "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_response_jobs_counters",
        ),
        sa.CheckConstraint(
            f"request_hash {_DIGEST} AND implementation_digest {_DIGEST} "
            f"AND plan_digest {_DIGEST}",
            name="chk_response_jobs_digests",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_response_jobs_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_response_jobs_authority"),
        _experiment_fk("response_jobs"),
        sa.ForeignKeyConstraint(
            ["batch_id", "experiment_id", "workspace_id"],
            [
                "response_job_batches.id",
                "response_job_batches.experiment_id",
                "response_job_batches.workspace_id",
            ],
            name="response_jobs_batch_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="response_jobs_run_id_fkey",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="response_jobs_spec_version_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["plan_registration_id"],
            ["pilot_catalogue_registrations.id"],
            name="response_jobs_plan_registration_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.workspace_id"],
            name="response_jobs_analysis_run_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="response_jobs_analysis_result_id_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "idx_response_jobs_workspace_state",
        "response_jobs",
        ["workspace_id", "state", "created_at"],
    )
    op.create_index(
        "idx_response_jobs_experiment_created", "response_jobs", ["experiment_id", "created_at"]
    )
    op.create_index("idx_response_jobs_batch", "response_jobs", ["batch_id"])
    op.create_table(
        "response_job_attempts",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("job_id", _UUID, nullable=False),
        sa.Column("attempt_number", sa.Integer, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("service_instance_id", _UUID, nullable=False),
        sa.Column("host_boot_id", _UUID, nullable=False),
        sa.Column("pid_namespace_inode", sa.BigInteger, nullable=False),
        sa.Column("supervisor_pid", sa.Integer, nullable=False),
        sa.Column("supervisor_start_ticks", sa.BigInteger, nullable=False),
        sa.Column("child_pid", sa.Integer, nullable=True),
        sa.Column("child_start_ticks", sa.BigInteger, nullable=True),
        sa.Column("claimed_at", _TIME, nullable=False),
        sa.Column("sql_deadline_at", _TIME, nullable=False),
        sa.Column("wall_deadline_at", _TIME, nullable=False),
        sa.Column("lease_expires_at", _TIME, nullable=False),
        sa.Column("heartbeat_at", _TIME, nullable=False),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column("backend_pid", sa.Integer, nullable=True),
        sa.Column("backend_start", _TIME, nullable=True),
        sa.Column("backend_application_name", sa.String(64), nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("terminal_reason", sa.String(40), nullable=True),
        sa.Column("exit_confirmed_at", _TIME, nullable=True),
        sa.Column("released_at", _TIME, nullable=True),
        sa.UniqueConstraint("token", name="uq_response_job_attempts_token"),
        sa.UniqueConstraint("job_id", "attempt_number", name="uq_response_job_attempts_number"),
        sa.CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_response_job_attempts_number"
        ),
        sa.CheckConstraint(
            "claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at "
            "AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at",
            name="chk_response_job_attempts_deadlines",
        ),
        sa.CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0",
            name="chk_response_job_attempts_process",
        ),
        sa.CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_response_job_attempts_backend",
        ),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL)) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL)",
            name="chk_response_job_attempts_terminal",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["response_jobs.id", "response_jobs.workspace_id"],
            name="response_job_attempts_job_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "uq_response_job_attempts_unreleased",
        "response_job_attempts",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_index(
        "idx_response_job_attempts_workspace_unreleased",
        "response_job_attempts",
        ["workspace_id"],
        postgresql_where=sa.text("released_at IS NULL"),
    )


def _analysis_targets():
    op.create_unique_constraint(
        "uq_analysis_runs_id_manifest", "analysis_runs", ["id", "input_manifest_id"]
    )
    op.create_unique_constraint(
        "uq_analysis_results_id_run", "analysis_results", ["id", "analysis_run_id"]
    )


def _result_pointers():
    op.create_table(
        "experiment_response_results",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("response_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("spec_version_id", _UUID, nullable=False),
        sa.Column("spec_version", sa.Integer, nullable=False),
        sa.Column("analysis_run_id", _UUID, nullable=False),
        sa.Column("analysis_result_id", _UUID, nullable=False),
        sa.Column("input_manifest_id", _UUID, nullable=False),
        sa.Column("job_id", _UUID, nullable=False),
        sa.Column("method", sa.String(30), nullable=False),
        sa.Column("implementation_digest", sa.String(64), nullable=False),
        sa.Column("run_data_revision", sa.BigInteger, nullable=False),
        sa.Column("catalogue_epoch", sa.BigInteger, nullable=False),
        sa.Column("plan_registration_id", _UUID, nullable=False),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("published_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "workspace_id", "response_id", "run_id", name="uq_experiment_response_results_pointer"
        ),
        sa.CheckConstraint(
            "spec_version > 0 AND run_data_revision >= 0 AND catalogue_epoch >= 0",
            name="chk_experiment_response_results_counters",
        ),
        sa.CheckConstraint(
            f"implementation_digest {_DIGEST} AND plan_digest {_DIGEST}",
            name="chk_experiment_response_results_digests",
        ),
        _experiment_fk("experiment_response_results"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_response_results_run_id_fkey",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="experiment_response_results_spec_version_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.workspace_id"],
            name="experiment_response_results_analysis_run_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="experiment_response_results_analysis_result_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="experiment_response_results_input_manifest_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["response_jobs.id", "response_jobs.workspace_id"],
            name="experiment_response_results_job_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["plan_registration_id"],
            ["pilot_catalogue_registrations.id"],
            name="experiment_response_results_plan_registration_id_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "idx_experiment_response_results_experiment",
        "experiment_response_results",
        ["experiment_id", "response_id"],
    )


def _guards():
    op.execute("""
        CREATE FUNCTION public.fermplot_refuse_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER trg_pilot_catalogue_registrations_immutable
        BEFORE UPDATE OR DELETE ON pilot_catalogue_registrations
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_change();
        CREATE TRIGGER trg_experiment_response_spec_versions_immutable
        BEFORE UPDATE ON experiment_response_spec_versions
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();
        CREATE TRIGGER trg_response_job_batches_immutable BEFORE UPDATE ON response_job_batches
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();

        CREATE FUNCTION public.fermplot_guard_active_pilot_plan() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'the active pilot plan control row cannot be removed'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.control_revision <> OLD.control_revision + 1 THEN
                RAISE EXCEPTION 'active pilot plan control revision must advance by one'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_active_pilot_catalogue_plan_guard
        BEFORE UPDATE OR DELETE ON active_pilot_catalogue_plan
        FOR EACH ROW EXECUTE FUNCTION fermplot_guard_active_pilot_plan();

        CREATE FUNCTION public.fermplot_check_primary_response() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE active_count integer; primary_count integer;
        BEGIN
            SELECT count(*) FILTER (WHERE retired_at IS NULL),
                   count(*) FILTER (WHERE retired_at IS NULL AND is_primary)
              INTO active_count, primary_count
              FROM public.experiment_response_definitions
             WHERE experiment_id = NEW.experiment_id;
            IF active_count > 0 AND primary_count <> 1 THEN
                RAISE EXCEPTION 'experiment % needs exactly one active primary response',
                    NEW.experiment_id USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_experiment_response_definitions_primary
        AFTER INSERT OR UPDATE ON experiment_response_definitions
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_primary_response();
        CREATE TRIGGER trg_experiment_response_definitions_immutable_lineage
        BEFORE UPDATE OF workspace_id, experiment_id ON experiment_response_definitions
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'workspace_id', 'experiment_id');

        CREATE FUNCTION public.fermplot_guard_response_job() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF ROW(NEW.id, NEW.workspace_id, NEW.experiment_id, NEW.batch_id, NEW.run_id,
                   NEW.response_id, NEW.spec_version_id, NEW.request_hash, NEW.method,
                   NEW.implementation_digest, NEW.plan_registration_id, NEW.plan_digest,
                   NEW.principal_id, NEW.principal_type, NEW.actor_name, NEW.credential_kind,
                   NEW.session_id, NEW.credential_expires_at, NEW.api_key_fingerprint,
                   NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.workspace_id, OLD.experiment_id, OLD.batch_id, OLD.run_id,
                   OLD.response_id, OLD.spec_version_id, OLD.request_hash, OLD.method,
                   OLD.implementation_digest, OLD.plan_registration_id, OLD.plan_digest,
                   OLD.principal_id, OLD.principal_type, OLD.actor_name, OLD.credential_kind,
                   OLD.session_id, OLD.credential_expires_at, OLD.api_key_fingerprint,
                   OLD.created_at) THEN
                RAISE EXCEPTION 'response job request identity is immutable'
                    USING ERRCODE = '23514';
            END IF;
            IF OLD.state IN ('succeeded', 'failed', 'cancelled') THEN
                RAISE EXCEPTION 'response job % is terminal', OLD.id USING ERRCODE = '23514';
            END IF;
            IF NEW.control_revision <> OLD.control_revision + 1 THEN
                RAISE EXCEPTION 'response job control revision must advance by one'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.attempt_count < OLD.attempt_count
               OR (OLD.cancel_requested_at IS NOT NULL
                   AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at)
               OR NOT (
                   (OLD.state = 'queued' AND NEW.state IN ('queued', 'running', 'failed',
                                                            'cancelled'))
                   OR (OLD.state = 'running' AND NEW.state IN ('running', 'queued',
                                                               'succeeded', 'failed',
                                                               'cancelled'))
               )
               OR (OLD.state = 'queued' AND NEW.state = 'running'
                   AND NEW.attempt_count <> OLD.attempt_count + 1)
               OR (OLD.state <> 'queued' AND NEW.state = 'running'
                   AND NEW.attempt_count <> OLD.attempt_count) THEN
                RAISE EXCEPTION 'invalid response job transition % -> %', OLD.state,
                    NEW.state USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_response_jobs_guard BEFORE UPDATE ON response_jobs
        FOR EACH ROW EXECUTE FUNCTION fermplot_guard_response_job();

        CREATE FUNCTION public.fermplot_guard_response_job_attempt() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF ROW(NEW.id, NEW.workspace_id, NEW.job_id, NEW.attempt_number, NEW.token,
                   NEW.service_instance_id, NEW.host_boot_id, NEW.pid_namespace_inode,
                   NEW.supervisor_pid, NEW.supervisor_start_ticks, NEW.claimed_at,
                   NEW.sql_deadline_at, NEW.wall_deadline_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.workspace_id, OLD.job_id, OLD.attempt_number, OLD.token,
                   OLD.service_instance_id, OLD.host_boot_id, OLD.pid_namespace_inode,
                   OLD.supervisor_pid, OLD.supervisor_start_ticks, OLD.claimed_at,
                   OLD.sql_deadline_at, OLD.wall_deadline_at)
               OR (OLD.child_pid IS NOT NULL AND ROW(NEW.child_pid, NEW.child_start_ticks)
                   IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks))
               OR (OLD.cancel_requested_at IS NOT NULL
                   AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at)
               OR (OLD.exit_confirmed_at IS NOT NULL
                   AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at)
               OR NEW.lease_expires_at < OLD.lease_expires_at
               OR NEW.heartbeat_at < OLD.heartbeat_at THEN
                RAISE EXCEPTION 'response job attempt identity is immutable'
                    USING ERRCODE = '23514';
            END IF;
            IF OLD.released_at IS NOT NULL THEN
                RAISE EXCEPTION 'response job attempt % is released', OLD.id
                    USING ERRCODE = '23514';
            END IF;
            IF OLD.finished_at IS NOT NULL AND (
                   ROW(NEW.finished_at, NEW.terminal_reason, NEW.lease_expires_at,
                       NEW.heartbeat_at, NEW.child_pid, NEW.child_start_ticks)
                   IS DISTINCT FROM
                   ROW(OLD.finished_at, OLD.terminal_reason, OLD.lease_expires_at,
                       OLD.heartbeat_at, OLD.child_pid, OLD.child_start_ticks)
                   OR (ROW(NEW.backend_pid, NEW.backend_start, NEW.backend_application_name)
                       IS DISTINCT FROM
                       ROW(OLD.backend_pid, OLD.backend_start, OLD.backend_application_name)
                       AND NEW.backend_pid IS NOT NULL)) THEN
                RAISE EXCEPTION 'response job attempt % is finished', OLD.id
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_response_job_attempts_guard BEFORE UPDATE ON response_job_attempts
        FOR EACH ROW EXECUTE FUNCTION fermplot_guard_response_job_attempt();

        CREATE FUNCTION public.fermplot_check_response_result_pointer() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE pinned_version integer; execution record;
        BEGIN
            SELECT version INTO pinned_version FROM public.experiment_response_spec_versions
             WHERE id = NEW.spec_version_id FOR KEY SHARE;
            SELECT run_id, workspace_id INTO execution FROM public.analysis_runs
             WHERE id = NEW.analysis_run_id FOR KEY SHARE;
            IF pinned_version IS DISTINCT FROM NEW.spec_version
               OR execution.run_id IS DISTINCT FROM NEW.run_id
               OR execution.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
                RAISE EXCEPTION 'response result pointer does not match its execution'
                    USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'UPDATE' AND (
                   ROW(NEW.id, NEW.workspace_id, NEW.experiment_id, NEW.response_id, NEW.run_id)
                   IS DISTINCT FROM
                   ROW(OLD.id, OLD.workspace_id, OLD.experiment_id, OLD.response_id, OLD.run_id)
                   OR NEW.spec_version < OLD.spec_version
                   OR NEW.run_data_revision < OLD.run_data_revision
                   OR NEW.catalogue_epoch < OLD.catalogue_epoch
                   OR NEW.published_at < OLD.published_at) THEN
                RAISE EXCEPTION 'response result pointer cannot move to older evidence'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_experiment_response_results_guard
        BEFORE INSERT OR UPDATE ON experiment_response_results
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_response_result_pointer();
    """)
    for table in (
        "pilot_catalogue_registrations",
        "active_pilot_catalogue_plan",
        "experiment_response_spec_versions",
        "response_job_batches",
        "response_jobs",
        "response_job_attempts",
        "experiment_response_results",
    ):
        op.execute(f"""
          CREATE TRIGGER retained_no_truncate BEFORE TRUNCATE ON public.{table}
            FOR EACH STATEMENT EXECUTE FUNCTION public.reject_retained_evidence_change();
        """)


def upgrade() -> None:
    """Add the response foundation without seeding any plan, response or job."""
    _pilot_plan_tables()
    _response_definition_tables()
    _control_tables()
    _analysis_targets()
    _job_tables()
    _result_pointers()
    _guards()
    _replace_audit_target_types(_AUDIT_TARGET_TYPES)


def downgrade() -> None:
    """Refuse to discard registered plans, retained executions or job history."""
    raise RuntimeError("Scientific response jobs cannot be downgraded")
