"""Add report export requests, fenced attempts, immutable output files and worker heartbeats.

Revision ID: report_exports_20260906_01
Revises: screening_imports_20260906_01
Create Date: 2026-09-06

An export request pins one frozen publication, the manifest hash it observed, a format
and a renderer profile, with the initiating credential identity and no secret. Attempts
are token-fenced claims with an absolute deadline; a file is the exact bytes one
successful attempt attached, refused any later change; workers record the profile and
build they serve. ``publication_id`` carries no foreign key until the publication rows
exist.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "report_exports_20260906_01"
down_revision = "screening_imports_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
FILE_MAX_BYTES = 64 * 1024 * 1024

TARGET_TYPES = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "board",
    "curation_action",
    "data_source",
    "delegated_credential",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "pilot_catalogue_plan",
    "process_phase",
    "report_export",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "screening_import",
    "upload",
    "user",
)
PREVIOUS_TARGET_TYPES = tuple(value for value in TARGET_TYPES if value != "report_export")

_AUTHORITY = (
    "credential_kind IN ('session','api_key','development') "
    "AND (credential_kind <> 'session' OR (session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL)) "
    "AND (credential_kind <> 'api_key' OR api_key_fingerprint ~ '^[0-9a-f]{64}$')"
)

_REQUEST_GUARD = """
CREATE FUNCTION public.fermplot_guard_report_export_request() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'report export request % is durable', OLD.id USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.publication_id, NEW.manifest_hash, NEW.format,
           NEW.renderer_profile, NEW.receipt_id, NEW.principal_id, NEW.principal_type,
           NEW.actor_name, NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
           NEW.api_key_fingerprint, NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.publication_id, OLD.manifest_hash, OLD.format,
           OLD.renderer_profile, OLD.receipt_id, OLD.principal_id, OLD.principal_type,
           OLD.actor_name, OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
           OLD.api_key_fingerprint, OLD.created_at) THEN
        RAISE EXCEPTION 'report export request identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.finished_at IS NOT NULL THEN
        RAISE EXCEPTION 'report export request % is terminal', OLD.id USING ERRCODE = '23514';
    END IF;
    IF NEW.control_revision <= OLD.control_revision
       OR NEW.attempt_count < OLD.attempt_count THEN
        RAISE EXCEPTION 'report export request % counters must advance', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_report_export_requests_guard BEFORE UPDATE OR DELETE
ON report_export_requests
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_report_export_request();
"""

_ATTEMPT_GUARD = """
CREATE FUNCTION public.fermplot_guard_report_export_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'report export attempt % is durable', OLD.id USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.request_id, NEW.attempt_number, NEW.token,
           NEW.renderer_build, NEW.service_instance_id, NEW.host_boot_id,
           NEW.pid_namespace_inode, NEW.supervisor_pid, NEW.supervisor_start_ticks,
           NEW.claimed_at, NEW.wall_deadline_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.request_id, OLD.attempt_number, OLD.token,
           OLD.renderer_build, OLD.service_instance_id, OLD.host_boot_id,
           OLD.pid_namespace_inode, OLD.supervisor_pid, OLD.supervisor_start_ticks,
           OLD.claimed_at, OLD.wall_deadline_at) THEN
        RAISE EXCEPTION 'report export attempt identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.child_pid IS NOT NULL
       AND ROW(NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks) THEN
        RAISE EXCEPTION 'report export attempt % child identity is fixed', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF OLD.released_at IS NOT NULL THEN
        RAISE EXCEPTION 'report export attempt % is released', OLD.id USING ERRCODE = '23514';
    END IF;
    IF OLD.finished_at IS NOT NULL
       AND ROW(NEW.finished_at, NEW.terminal_reason) IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason) THEN
        RAISE EXCEPTION 'report export attempt % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
    IF OLD.exit_confirmed_at IS NOT NULL
       AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at THEN
        RAISE EXCEPTION 'report export attempt % exit proof is recorded once', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_report_export_attempts_guard BEFORE UPDATE OR DELETE
ON report_export_attempts
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_report_export_attempt();
"""

_FILE_GUARD = """
CREATE FUNCTION public.fermplot_guard_report_export_file() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'report export files are immutable' USING ERRCODE = '23514';
END $$;
CREATE TRIGGER trg_report_export_files_immutable BEFORE UPDATE OR DELETE
ON report_export_files FOR EACH ROW EXECUTE FUNCTION fermplot_guard_report_export_file();
CREATE TRIGGER trg_report_export_files_no_truncate BEFORE TRUNCATE
ON report_export_files FOR EACH STATEMENT EXECUTE FUNCTION fermplot_guard_report_export_file();
"""


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _workspace_owner() -> sa.Column:
    return sa.Column(
        "workspace_id", _UUID, sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )


def _create_requests() -> None:
    op.create_table(
        "report_export_requests",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("publication_id", _UUID, nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("format", sa.String(4), nullable=False),
        sa.Column("renderer_profile", sa.String(32), nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("state", sa.String(12), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("failure_code", sa.String(48), nullable=True),
        sa.Column("attempt_count", sa.SmallInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("output_id", _UUID, nullable=True),
        sa.Column("control_revision", sa.BigInteger, nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_report_export_requests_id_workspace"),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'failed')",
            name="chk_report_export_requests_state",
        ),
        sa.CheckConstraint(
            "(state IN ('succeeded','failed')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (output_id IS NOT NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_report_export_requests_outcome",
        ),
        sa.CheckConstraint(
            "format IN ('html', 'pdf') AND renderer_profile IN ('publication-v1')"
            " AND manifest_hash ~ '^[0-9a-f]{64}$'"
            " AND attempt_count BETWEEN 0 AND 3 AND control_revision > 0",
            name="chk_report_export_requests_identity",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_report_export_requests_principal"
        ),
        sa.CheckConstraint(_AUTHORITY, name="chk_report_export_requests_authority"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="report_export_requests_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_report_export_requests_queued",
        "report_export_requests",
        ["renderer_profile", "created_at"],
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "idx_report_export_requests_publication",
        "report_export_requests",
        ["workspace_id", "publication_id"],
    )
    op.execute(_REQUEST_GUARD)


def _create_attempts() -> None:
    op.create_table(
        "report_export_attempts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("request_id", _UUID, nullable=False),
        sa.Column("attempt_number", sa.SmallInteger, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("renderer_build", sa.String(64), nullable=False),
        sa.Column("service_instance_id", _UUID, nullable=False),
        sa.Column("host_boot_id", _UUID, nullable=False),
        sa.Column("pid_namespace_inode", sa.BigInteger, nullable=False),
        sa.Column("supervisor_pid", sa.Integer, nullable=False),
        sa.Column("supervisor_start_ticks", sa.BigInteger, nullable=False),
        sa.Column("child_pid", sa.Integer, nullable=True),
        sa.Column("child_start_ticks", sa.BigInteger, nullable=True),
        sa.Column("claimed_at", _TIME, nullable=False),
        sa.Column("wall_deadline_at", _TIME, nullable=False),
        sa.Column("lease_expires_at", _TIME, nullable=False),
        sa.Column("heartbeat_at", _TIME, nullable=False),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("terminal_reason", sa.String(40), nullable=True),
        sa.Column("exit_confirmed_at", _TIME, nullable=True),
        sa.Column("released_at", _TIME, nullable=True),
        sa.UniqueConstraint("token", name="uq_report_export_attempts_token"),
        sa.UniqueConstraint("id", "request_id", name="uq_report_export_attempts_id_request"),
        sa.UniqueConstraint(
            "request_id", "attempt_number", name="uq_report_export_attempts_number"
        ),
        sa.CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_report_export_attempts_number"
        ),
        sa.CheckConstraint(
            "claimed_at < wall_deadline_at AND lease_expires_at > claimed_at "
            "AND heartbeat_at >= claimed_at",
            name="chk_report_export_attempts_deadlines",
        ),
        sa.CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0 "
            "AND renderer_build ~ '^[0-9a-f]{64}$'",
            name="chk_report_export_attempts_process",
        ),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL))",
            name="chk_report_export_attempts_terminal",
        ),
        sa.ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            ["report_export_requests.id", "report_export_requests.workspace_id"],
            name="report_export_attempts_request_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "idx_report_export_attempts_live",
        "report_export_attempts",
        ["lease_expires_at"],
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.execute(_ATTEMPT_GUARD)


def _create_files() -> None:
    op.create_table(
        "report_export_files",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("request_id", _UUID, nullable=False),
        sa.Column("attempt_id", _UUID, nullable=False),
        sa.Column("publication_id", _UUID, nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("format", sa.String(4), nullable=False),
        sa.Column("renderer_profile", sa.String(32), nullable=False),
        sa.Column("renderer_build", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(64), nullable=False),
        sa.Column("filename", sa.String(128), nullable=False),
        sa.Column("byte_length", sa.Integer, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column("digests", JSONB, nullable=False),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("attempt_id", name="uq_report_export_files_attempt"),
        sa.UniqueConstraint(
            "id", "request_id", "workspace_id", name="uq_report_export_files_request"
        ),
        sa.CheckConstraint(
            f"byte_length BETWEEN 1 AND {FILE_MAX_BYTES} "
            "AND byte_length = octet_length(content) AND sha256 ~ '^[0-9a-f]{64}$' "
            "AND manifest_hash ~ '^[0-9a-f]{64}$' AND renderer_build ~ '^[0-9a-f]{64}$'",
            name="chk_report_export_files_bytes",
        ),
        sa.CheckConstraint(
            "format IN ('html', 'pdf') AND renderer_profile IN ('publication-v1')"
            " AND media_type IN ('text/html; charset=utf-8','application/pdf')"
            " AND filename ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'",
            name="chk_report_export_files_identity",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(digests) = 'object' AND octet_length(digests::text) <= 4096",
            name="chk_report_export_files_digests",
        ),
        sa.ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            ["report_export_requests.id", "report_export_requests.workspace_id"],
            name="report_export_files_request_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id", "request_id"],
            ["report_export_attempts.id", "report_export_attempts.request_id"],
            name="report_export_files_attempt_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.execute(_FILE_GUARD)
    op.create_foreign_key(
        "report_export_requests_output_fkey",
        "report_export_requests",
        "report_export_files",
        ["output_id", "id", "workspace_id"],
        ["id", "request_id", "workspace_id"],
        ondelete="RESTRICT",
        deferrable=True,
        initially="DEFERRED",
    )


def _create_workers() -> None:
    op.create_table(
        "report_export_workers",
        sa.Column("service_instance_id", _UUID, primary_key=True),
        sa.Column("renderer_profile", sa.String(32), nullable=False),
        sa.Column("renderer_build", sa.String(64), nullable=False),
        sa.Column("host_boot_id", _UUID, nullable=False),
        sa.Column("pid_namespace_inode", sa.BigInteger, nullable=False),
        sa.Column("pid", sa.Integer, nullable=False),
        sa.Column("sandbox", sa.String(32), nullable=False),
        sa.Column("started_at", _TIME, nullable=False),
        sa.Column("heartbeat_at", _TIME, nullable=False),
        sa.CheckConstraint(
            "renderer_profile IN ('publication-v1') AND renderer_build ~ '^[0-9a-f]{64}$' "
            "AND heartbeat_at >= started_at AND pid > 0 AND pid_namespace_inode > 0",
            name="chk_report_export_workers_identity",
        ),
    )
    op.create_index(
        "idx_report_export_workers_profile",
        "report_export_workers",
        ["renderer_profile", "heartbeat_at"],
    )


def upgrade() -> None:
    """Create the export control rows, the immutable file store and the worker registry."""
    _replace_audit_target_types(TARGET_TYPES)
    _create_requests()
    _create_attempts()
    _create_files()
    _create_workers()


def downgrade() -> None:
    """Drop the export tables; existing report_export audit rows block the target rollback."""
    op.drop_constraint(
        "report_export_requests_output_fkey", "report_export_requests", type_="foreignkey"
    )
    for table in (
        "report_export_workers",
        "report_export_files",
        "report_export_attempts",
        "report_export_requests",
    ):
        op.drop_table(table)
    for function in (
        "fermplot_guard_report_export_file",
        "fermplot_guard_report_export_attempt",
        "fermplot_guard_report_export_request",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES)
