"""Run response previews as jobs: drop the preview attempt table, add the subject table.

A preview is now a ``preview`` job on ``jobs`` with no receipt, and ``response_previews``
holds its request and its bounded payload under the job's id. No preview row is copied:
a preview lives for ten seconds and the worker that ran it stops for the deploy. A
preparation admission an old preview row still held is marked finished, so it stops
counting against its workspace and principal.

Alpha needs no corpus reload. Downgrade deletes every preview job with its subject row
and restores the old table empty.

Revision ID: preview_job_kind_20261119_01
Revises: drop_affected_ids_20261116_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "preview_job_kind_20261119_01"
down_revision = "drop_affected_ids_20261116_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_DIGESTS = "request_digest ~ '^[0-9a-f]{64}$' AND spec_digest ~ '^[0-9a-f]{64}$'"
_REQUEST = "jsonb_typeof(request) = 'object' AND octet_length(request::text) <= 65536"
_PAYLOAD = (
    "(payload IS NULL) = (payload_bytes IS NULL) "
    "AND (payload IS NULL OR (jsonb_typeof(payload) = 'object' "
    "AND payload_bytes > 0 AND payload_bytes <= 5242880 "
    "AND octet_length(payload::text) <= 5242880))"
)

_GUARD = """
CREATE FUNCTION public.fermplot_guard_response_preview() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id, NEW.workspace_id, NEW.experiment_id, NEW.run_id, NEW.request,
           NEW.request_digest, NEW.spec_digest, NEW.plan_registration_id, NEW.deadline_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.experiment_id, OLD.run_id, OLD.request,
           OLD.request_digest, OLD.spec_digest, OLD.plan_registration_id, OLD.deadline_at) THEN
        RAISE EXCEPTION 'response preview identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.payload IS NOT NULL AND (
           OLD.payload IS NOT NULL
           OR NOT EXISTS (
               SELECT 1 FROM public.jobs WHERE jobs.id = NEW.id AND jobs.state = 'running'
           )) THEN
        RAISE EXCEPTION 'response preview % takes a payload once, while its job runs', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_response_previews_guard BEFORE UPDATE ON public.response_previews
FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_preview();
"""

_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
_PROCESS_CHECK = (
    "(claimed_at IS NULL) = (service_instance_id IS NULL) "
    "AND (claimed_at IS NULL) = (host_boot_id IS NULL) "
    "AND (claimed_at IS NULL) = (pid_namespace_inode IS NULL) "
    "AND (claimed_at IS NULL) = (supervisor_pid IS NULL) "
    "AND (claimed_at IS NULL) = (supervisor_start_ticks IS NULL) "
    "AND (pid_namespace_inode IS NULL OR pid_namespace_inode > 0) "
    "AND (supervisor_pid IS NULL OR supervisor_pid > 0) "
    "AND (supervisor_start_ticks IS NULL OR supervisor_start_ticks >= 0) "
    "AND (child_pid IS NULL) = (child_start_ticks IS NULL) "
    "AND (child_pid IS NULL OR child_pid > 0) "
    "AND (child_pid IS NULL OR claimed_at IS NOT NULL)"
)
_TERMINAL_CHECK = (
    "(finished_at IS NULL) = (terminal_reason IS NULL) "
    "AND (released_at IS NULL OR (finished_at IS NOT NULL "
    "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL)) "
    "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL)"
)
_PAYLOAD_CHECK = (
    "(payload IS NULL) = (payload_bytes IS NULL) "
    "AND (payload IS NULL OR (jsonb_typeof(payload) = 'object' "
    "AND payload_bytes > 0 AND payload_bytes <= 5242880 "
    "AND octet_length(payload::text) <= 5242880)) "
    "AND (payload IS NULL OR finished_at IS NOT NULL)"
)

_UNCHANGED_ON_RELEASE = """
ROW(NEW.finished_at, NEW.terminal_reason, NEW.released_at, NEW.exit_confirmed_at,
    NEW.cancel_requested_at, NEW.backend_pid, NEW.backend_start,
    NEW.backend_application_name, NEW.child_pid, NEW.child_start_ticks)
IS NOT DISTINCT FROM
ROW(OLD.finished_at, OLD.terminal_reason, OLD.released_at, OLD.exit_confirmed_at,
    OLD.cancel_requested_at, OLD.backend_pid, OLD.backend_start,
    OLD.backend_application_name, OLD.child_pid, OLD.child_start_ticks)
"""

_IDENTITY = """
    IF ROW(NEW.id, NEW.admission_id, NEW.workspace_id, NEW.principal_id, NEW.principal_type,
           NEW.actor_name, NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
           NEW.api_key_fingerprint, NEW.experiment_id, NEW.run_id, NEW.token, NEW.request,
           NEW.request_digest, NEW.spec_digest, NEW.plan_registration_id, NEW.deadline_at,
           NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.admission_id, OLD.workspace_id, OLD.principal_id, OLD.principal_type,
           OLD.actor_name, OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
           OLD.api_key_fingerprint, OLD.experiment_id, OLD.run_id, OLD.token, OLD.request,
           OLD.request_digest, OLD.spec_digest, OLD.plan_registration_id, OLD.deadline_at,
           OLD.created_at)
       OR (OLD.claimed_at IS NOT NULL
           AND ROW(NEW.claimed_at, NEW.service_instance_id, NEW.host_boot_id,
                   NEW.pid_namespace_inode, NEW.supervisor_pid, NEW.supervisor_start_ticks)
           IS DISTINCT FROM
           ROW(OLD.claimed_at, OLD.service_instance_id, OLD.host_boot_id,
               OLD.pid_namespace_inode, OLD.supervisor_pid, OLD.supervisor_start_ticks))
       OR (OLD.child_pid IS NOT NULL AND ROW(NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks))
       OR (OLD.cancel_requested_at IS NOT NULL
           AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at)
       OR (OLD.exit_confirmed_at IS NOT NULL
           AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at) THEN
        RAISE EXCEPTION 'scientific preview identity is immutable' USING ERRCODE = '23514';
    END IF;
"""

_FINISHED = """
    IF OLD.finished_at IS NOT NULL AND (
           ROW(NEW.finished_at, NEW.terminal_reason, NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason, OLD.child_pid, OLD.child_start_ticks)
           OR (NEW.payload IS NOT NULL AND OLD.payload IS NULL)
           OR (ROW(NEW.backend_pid, NEW.backend_start, NEW.backend_application_name)
               IS DISTINCT FROM
               ROW(OLD.backend_pid, OLD.backend_start, OLD.backend_application_name)
               AND NEW.backend_pid IS NOT NULL)) THEN
        RAISE EXCEPTION 'scientific preview % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_OLD_GUARD = f"""
CREATE FUNCTION public.fermplot_guard_scientific_preview_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
{_IDENTITY}
    IF OLD.released_at IS NOT NULL AND NOT (
           OLD.payload IS NOT NULL AND NEW.payload IS NULL AND NEW.payload_bytes IS NULL
           AND {_UNCHANGED_ON_RELEASE}) THEN
        RAISE EXCEPTION 'scientific preview % is released', OLD.id USING ERRCODE = '23514';
    END IF;
{_FINISHED}
    RETURN NEW;
END $$;
CREATE TRIGGER trg_scientific_preview_attempts_guard BEFORE UPDATE
ON scientific_preview_attempts
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_scientific_preview_attempt();
"""


def upgrade() -> None:
    """Finish the admissions old previews held, drop their table and add the subject table."""
    op.execute(
        "UPDATE scientific_preparation_admissions SET finished_at = clock_timestamp() "
        "WHERE finished_at IS NULL "
        "AND id IN (SELECT admission_id FROM scientific_preview_attempts)"
    )
    op.execute("DROP TABLE scientific_preview_attempts")
    op.execute("DROP FUNCTION public.fermplot_guard_scientific_preview_attempt()")
    op.create_table(
        "response_previews",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("spec_digest", sa.String(64), nullable=False),
        sa.Column(
            "plan_registration_id",
            _UUID,
            sa.ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("deadline_at", _TIME, nullable=False),
        sa.Column("payload", JSONB, nullable=True),
        sa.Column("payload_bytes", sa.Integer, nullable=True),
        sa.CheckConstraint(_DIGESTS, name="chk_response_previews_digests"),
        sa.CheckConstraint(_REQUEST, name="chk_response_previews_request"),
        sa.CheckConstraint(_PAYLOAD, name="chk_response_previews_payload"),
        sa.ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="response_previews_job_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="response_previews_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="response_previews_run_id_fkey",
            ondelete="NO ACTION",
        ),
    )
    op.execute(_GUARD)


def downgrade() -> None:
    """Delete preview jobs with their subject rows and restore the old table empty."""
    op.execute("DELETE FROM jobs WHERE kind = 'preview'")
    op.execute("DROP TABLE response_previews")
    op.execute("DROP FUNCTION public.fermplot_guard_response_preview()")
    op.create_table(
        "scientific_preview_attempts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("admission_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("spec_digest", sa.String(64), nullable=False),
        sa.Column(
            "plan_registration_id",
            _UUID,
            sa.ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("deadline_at", _TIME, nullable=False),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("claimed_at", _TIME, nullable=True),
        sa.Column("service_instance_id", _UUID, nullable=True),
        sa.Column("host_boot_id", _UUID, nullable=True),
        sa.Column("pid_namespace_inode", sa.BigInteger, nullable=True),
        sa.Column("supervisor_pid", sa.Integer, nullable=True),
        sa.Column("supervisor_start_ticks", sa.BigInteger, nullable=True),
        sa.Column("child_pid", sa.Integer, nullable=True),
        sa.Column("child_start_ticks", sa.BigInteger, nullable=True),
        sa.Column("backend_pid", sa.Integer, nullable=True),
        sa.Column("backend_start", _TIME, nullable=True),
        sa.Column("backend_application_name", sa.String(64), nullable=True),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("terminal_reason", sa.String(40), nullable=True),
        sa.Column("payload", JSONB, nullable=True),
        sa.Column("payload_bytes", sa.Integer, nullable=True),
        sa.Column("exit_confirmed_at", _TIME, nullable=True),
        sa.Column("released_at", _TIME, nullable=True),
        sa.UniqueConstraint("token", name="uq_scientific_preview_attempts_token"),
        sa.UniqueConstraint("admission_id", name="uq_scientific_preview_attempts_admission"),
        sa.CheckConstraint(
            _DIGESTS,
            name="chk_scientific_preview_attempts_digests",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(request) = 'object' AND octet_length(request::text) <= 65536",
            name="chk_scientific_preview_attempts_request",
        ),
        sa.CheckConstraint(
            "deadline_at > created_at", name="chk_scientific_preview_attempts_deadline"
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')",
            name="chk_scientific_preview_attempts_principal",
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_scientific_preview_attempts_authority"),
        sa.CheckConstraint(_PROCESS_CHECK, name="chk_scientific_preview_attempts_process"),
        sa.CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_scientific_preview_attempts_backend",
        ),
        sa.CheckConstraint(_TERMINAL_CHECK, name="chk_scientific_preview_attempts_terminal"),
        sa.CheckConstraint(_PAYLOAD_CHECK, name="chk_scientific_preview_attempts_payload"),
        sa.ForeignKeyConstraint(
            ["admission_id"],
            ["scientific_preparation_admissions.id"],
            name="scientific_preview_attempts_admission_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="scientific_preview_attempts_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="scientific_preview_attempts_run_id_fkey",
            ondelete="NO ACTION",
        ),
    )
    op.create_index(
        "idx_scientific_preview_attempts_pending",
        "scientific_preview_attempts",
        ["created_at"],
        postgresql_where=sa.text("claimed_at IS NULL AND finished_at IS NULL"),
    )
    op.create_index(
        "idx_scientific_preview_attempts_unreleased",
        "scientific_preview_attempts",
        ["workspace_id"],
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.execute(_OLD_GUARD)
