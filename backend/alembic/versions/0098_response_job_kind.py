"""Move scalar response jobs onto the jobs table.

Every response job gets a ``jobs`` row with its id. The response job keeps what it
computes and the result it publishes; its state, attempts, failure, cancellation,
admission order and initiating credential now live on the job, and the job's receipt is
its batch's. The attempt table and its guard go.

- ``queued`` stays ``queued``. ``running`` returns to ``queued`` with its attempt count,
  because the worker that ran it stops for the deploy. A ``running`` job whose
  cancellation was requested ends ``cancelled``, and one already at its attempt limit
  ends ``failed`` with ``lease_expired``. A job whose state changes here advances its
  control revision by one, so an ETag read before the deploy no longer matches it. No
  attempt's registered backend is carried over: the deploy ends every session on the
  database before it migrates.
- A terminal job keeps its state, finish time, cancel request, failure code and detail.
  The retired code ``supervisor_lost`` becomes ``lease_expired``, and
  ``child_identity_mismatch`` and ``child_start_failed`` become ``internal_error``.
- The admission order becomes the job's enqueue order, so result pointers still advance
  in admission order.

Alpha needs no corpus reload. Downgrade refuses while any response job exists, because
the attempt history is gone, and otherwise restores the empty columns and tables.

Revision ID: response_job_kind_20261118_01
Revises: batch_intents_20261116_01
Create Date: 2026-11-18
"""

import sqlalchemy as sa
from alembic import op

revision = "response_job_kind_20261118_01"
down_revision = "batch_intents_20261116_01"
branch_labels = None
depends_on = None

_KIND = "response"
_MAX_ATTEMPTS = 3
_AUTHORITY = (
    "principal_id, principal_type, actor_name, credential_kind, session_id, "
    "credential_expires_at, api_key_fingerprint"
)
_MOVED = (
    *_AUTHORITY.split(", "), "state", "failure_code", "attempt_count", "control_revision",
    "cancel_requested_at", "finished_at", "failure_detail", "admission_order",
)
_IN_FLIGHT = "r.state = 'running' OR (r.state = 'queued' AND r.attempt_count >= :limit)"
_DEPENDENCIES = (
    "(dependency_digest IS NULL "
    "AND resolver_implementation_digest IS NULL AND run_data_revision IS NULL "
    "AND catalogue_epoch IS NULL) OR (dependency_digest IS NOT NULL "
    "AND dependency_digest ~ '^[0-9a-f]{64}$' "
    "AND resolver_implementation_digest IS NOT NULL "
    "AND resolver_implementation_digest ~ '^[0-9a-f]{64}$' "
    "AND run_data_revision IS NOT NULL AND run_data_revision >= 0 "
    "AND catalogue_epoch IS NOT NULL AND catalogue_epoch >= 0)"
)

_JOBS = f"""
WITH moved AS (
    SELECT r.*,
           CASE WHEN NOT ({_IN_FLIGHT}) THEN r.state
                WHEN r.cancel_requested_at IS NOT NULL THEN 'cancelled'
                WHEN r.attempt_count >= :limit THEN 'failed'
                ELSE 'queued' END AS next_state
    FROM response_jobs AS r
)
INSERT INTO jobs (
    id, workspace_id, kind, max_attempts, attempt_count, control_revision, enqueue_order,
    receipt_id, {_AUTHORITY}, created_at, run_after, state, cancel_requested_at,
    error_code, error_detail, finished_at
)
SELECT m.id, m.workspace_id, :kind, :limit, m.attempt_count,
       m.control_revision + (m.next_state <> m.state)::int, m.admission_order,
       b.receipt_id, {", ".join(f"m.{column}" for column in _AUTHORITY.split(", "))},
       m.created_at, m.created_at, m.next_state, m.cancel_requested_at,
       CASE WHEN m.failure_code = 'supervisor_lost' THEN 'lease_expired'
            WHEN m.failure_code IN ('child_identity_mismatch', 'child_start_failed')
                 THEN 'internal_error'
            WHEN m.next_state = 'failed' AND m.state <> 'failed' THEN 'lease_expired'
            ELSE m.failure_code END,
       m.failure_detail,
       CASE WHEN m.next_state <> m.state AND m.next_state IN ('failed', 'cancelled')
            THEN CURRENT_TIMESTAMP ELSE m.finished_at END
FROM moved AS m
JOIN response_job_batches AS b ON b.id = m.batch_id
ORDER BY m.admission_order
"""

_ENQUEUE_ORDER = """
SELECT setval(
    'public.jobs_enqueue_order_seq',
    greatest(
        (SELECT last_value FROM public.jobs_enqueue_order_seq),
        (SELECT max(enqueue_order) FROM public.jobs)
    )
)
"""

_GUARD = """
CREATE FUNCTION public.fermplot_guard_response_job() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.dependency_digest IS NULL THEN
            RAISE EXCEPTION 'new response jobs require dependency pins'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF to_jsonb(NEW) - ARRAY['analysis_run_id', 'analysis_result_id']
       IS DISTINCT FROM to_jsonb(OLD) - ARRAY['analysis_run_id', 'analysis_result_id'] THEN
        RAISE EXCEPTION 'response job identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.analysis_run_id IS NOT NULL THEN
        RAISE EXCEPTION 'response job % is published', OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_response_jobs_guard BEFORE INSERT OR UPDATE ON public.response_jobs
FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_job();
"""

_OUTCOME = f"""
CREATE FUNCTION public.fermplot_check_response_job_outcome() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.jobs WHERE id = NEW.id)
       AND (TG_TABLE_NAME = 'jobs'
            OR EXISTS (SELECT 1 FROM public.response_jobs WHERE id = NEW.id))
       AND NOT EXISTS (
           SELECT 1 FROM public.jobs AS j
           JOIN public.response_jobs AS r ON r.id = j.id
           WHERE j.id = NEW.id AND j.kind = '{_KIND}'
             AND (j.state = 'succeeded') = (r.analysis_run_id IS NOT NULL)
       )
    THEN
        RAISE EXCEPTION
            'response job % has a result exactly when its job succeeded', NEW.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER trg_response_jobs_outcome
AFTER INSERT OR UPDATE OF analysis_run_id ON public.response_jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_response_job_outcome();
CREATE CONSTRAINT TRIGGER trg_jobs_response_outcome
AFTER INSERT OR UPDATE OF state ON public.jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (NEW.kind = '{_KIND}')
EXECUTE FUNCTION public.fermplot_check_response_job_outcome();
"""

_RESULT_ORDER = """
CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE previous_order bigint; next_order bigint;
BEGIN
    SELECT enqueue_order INTO previous_order FROM public.jobs WHERE id = OLD.job_id;
    SELECT enqueue_order INTO next_order FROM public.jobs WHERE id = NEW.job_id;
    IF next_order < previous_order THEN
        RAISE EXCEPTION 'response result pointer cannot move to an older admission'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    """Give each response job its job, then drop what the job now holds."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    bind.execute(sa.text(_JOBS), {"kind": _KIND, "limit": _MAX_ATTEMPTS})
    bind.execute(sa.text(_ENQUEUE_ORDER))
    op.drop_table("response_job_attempts")
    op.execute("DROP FUNCTION public.fermplot_guard_response_job_attempt()")
    op.execute("DROP TRIGGER trg_response_jobs_guard ON public.response_jobs")
    op.execute("DROP FUNCTION public.fermplot_guard_response_job()")
    op.execute("DROP TRIGGER trg_response_jobs_dependencies ON public.response_jobs")
    op.execute("DROP FUNCTION public.fermplot_guard_response_dependencies()")
    op.execute(_RESULT_ORDER)
    op.drop_constraint("chk_response_jobs_outcome", "response_jobs", type_="check")
    op.drop_constraint("chk_response_jobs_dependencies", "response_jobs", type_="check")
    op.drop_index("idx_response_jobs_dependency", table_name="response_jobs")
    op.drop_index("idx_response_jobs_workspace_state", table_name="response_jobs")
    for column in _MOVED:
        op.drop_column("response_jobs", column)
    op.create_check_constraint(
        "chk_response_jobs_result",
        "response_jobs",
        "(analysis_run_id IS NULL) = (analysis_result_id IS NULL)",
    )
    op.create_check_constraint("chk_response_jobs_dependencies", "response_jobs", _DEPENDENCIES)
    op.create_index(
        "idx_response_jobs_dependency",
        "response_jobs",
        ["workspace_id", "experiment_id", "dependency_digest"],
    )
    op.create_foreign_key(
        "response_jobs_job_fkey",
        "response_jobs",
        "jobs",
        ["id", "workspace_id"],
        ["id", "workspace_id"],
    )
    op.execute(_GUARD)
    op.execute(_OUTCOME)


_OLD_RESULT_ORDER = """
CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE previous_job record; next_job record;
BEGIN
    SELECT admission_order, dependency_digest INTO previous_job
      FROM public.response_jobs WHERE id = OLD.job_id;
    SELECT admission_order, dependency_digest INTO next_job
      FROM public.response_jobs WHERE id = NEW.job_id;
    IF next_job.admission_order < previous_job.admission_order THEN
        RAISE EXCEPTION 'response result pointer cannot move to an older admission'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""

_OLD_COLUMNS = """
CREATE SEQUENCE public.response_job_admission_order_seq;
ALTER TABLE public.response_jobs
    ADD COLUMN principal_id uuid NOT NULL,
    ADD COLUMN principal_type character varying(10) NOT NULL,
    ADD COLUMN actor_name character varying(255) NOT NULL,
    ADD COLUMN credential_kind character varying(12) NOT NULL,
    ADD COLUMN session_id uuid,
    ADD COLUMN credential_expires_at timestamp with time zone,
    ADD COLUMN api_key_fingerprint character varying(64),
    ADD COLUMN state character varying(12) DEFAULT 'queued' NOT NULL,
    ADD COLUMN failure_code character varying(40),
    ADD COLUMN attempt_count integer DEFAULT 0 NOT NULL,
    ADD COLUMN control_revision bigint DEFAULT 0 NOT NULL,
    ADD COLUMN cancel_requested_at timestamp with time zone,
    ADD COLUMN finished_at timestamp with time zone,
    ADD COLUMN failure_detail jsonb,
    ADD COLUMN admission_order bigint
        DEFAULT nextval('public.response_job_admission_order_seq') NOT NULL;
ALTER SEQUENCE public.response_job_admission_order_seq
    OWNED BY public.response_jobs.admission_order;
"""

_OLD_FAILURE_CODES = (
    "authority_revoked", "busy_contention", "cancelled", "capability_disabled",
    "catalogue_changed", "child_identity_mismatch", "child_start_failed", "deadline_exceeded",
    "dependencies_changed", "fence_missing", "implementation_changed", "internal_error",
    "lease_expired", "lease_lost", "plan_changed", "publication_fence_failed",
    "response_retired", "spec_version_stale", "sql_deadline_exceeded", "storage_refused",
    "supervisor_lost", "worker_stopped",
)
_OLD_AUTHORITY = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
_OLD_CHECKS = {
    "chk_response_jobs_authority": _OLD_AUTHORITY,
    "chk_response_jobs_counters": (
        "attempt_count BETWEEN 0 AND 3 AND control_revision >= 0 "
        "AND (state <> 'running' OR attempt_count > 0)"
    ),
    "chk_response_jobs_dependencies": f"admission_order > 0 AND ({_DEPENDENCIES})",
    "chk_response_jobs_failure_code": "failure_code IN ("
    + ", ".join(f"'{code}'" for code in _OLD_FAILURE_CODES) + ")",
    "chk_response_jobs_failure_detail": (
        "failure_detail IS NULL OR (failure_code IS NOT NULL "
        "AND jsonb_typeof(failure_detail) = 'object' "
        "AND octet_length(failure_detail::text) <= 4096)"
    ),
    "chk_response_jobs_outcome": (
        "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
        "AND (state = 'succeeded') = (analysis_run_id IS NOT NULL) "
        "AND (analysis_run_id IS NULL) = (analysis_result_id IS NULL) "
        "AND (state = 'failed') = (failure_code IS NOT NULL) "
        "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL)"
    ),
    "chk_response_jobs_principal": "principal_type IN ('user','service')",
    "chk_response_jobs_queued_uncancelled": "state <> 'queued' OR cancel_requested_at IS NULL",
    "chk_response_jobs_state": (
        "state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')"
    ),
}

_OLD_DEPENDENCY_GUARD = """
CREATE FUNCTION public.fermplot_guard_response_dependencies() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.dependency_digest IS NULL THEN
        RAISE EXCEPTION 'new response jobs require dependency pins' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND
        ROW(NEW.resolver_implementation_digest, NEW.dependency_digest,
            NEW.run_data_revision, NEW.catalogue_epoch, NEW.admission_order)
        IS DISTINCT FROM
        ROW(OLD.resolver_implementation_digest, OLD.dependency_digest,
            OLD.run_data_revision, OLD.catalogue_epoch, OLD.admission_order) THEN
        RAISE EXCEPTION 'response job dependency identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_response_jobs_dependencies BEFORE INSERT OR UPDATE ON public.response_jobs
FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_dependencies();
"""

_OLD_ATTEMPTS = """
CREATE TABLE public.response_job_attempts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    job_id uuid NOT NULL,
    attempt_number integer NOT NULL,
    token uuid NOT NULL,
    service_instance_id uuid NOT NULL,
    host_boot_id uuid NOT NULL,
    pid_namespace_inode bigint NOT NULL,
    supervisor_pid integer NOT NULL,
    supervisor_start_ticks bigint NOT NULL,
    child_pid integer,
    child_start_ticks bigint,
    claimed_at timestamp with time zone NOT NULL,
    sql_deadline_at timestamp with time zone NOT NULL,
    wall_deadline_at timestamp with time zone NOT NULL,
    lease_expires_at timestamp with time zone NOT NULL,
    heartbeat_at timestamp with time zone NOT NULL,
    cancel_requested_at timestamp with time zone,
    backend_pid integer,
    backend_start timestamp with time zone,
    backend_application_name character varying(64),
    finished_at timestamp with time zone,
    terminal_reason character varying(40),
    exit_confirmed_at timestamp with time zone,
    released_at timestamp with time zone,
    CONSTRAINT response_job_attempts_pkey PRIMARY KEY (id),
    CONSTRAINT uq_response_job_attempts_number UNIQUE (job_id, attempt_number),
    CONSTRAINT uq_response_job_attempts_token UNIQUE (token),
    CONSTRAINT chk_response_job_attempts_backend CHECK (
        (backend_pid IS NULL) = (backend_start IS NULL)
        AND (backend_pid IS NULL) = (backend_application_name IS NULL)),
    CONSTRAINT chk_response_job_attempts_deadlines CHECK (
        claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at
        AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at),
    CONSTRAINT chk_response_job_attempts_number CHECK (attempt_number BETWEEN 1 AND 3),
    CONSTRAINT chk_response_job_attempts_process CHECK (
        (child_pid IS NULL) = (child_start_ticks IS NULL)
        AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0
        AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0),
    CONSTRAINT chk_response_job_attempts_reason CHECK (terminal_reason IN (REASONS)),
    CONSTRAINT chk_response_job_attempts_terminal CHECK (
        (finished_at IS NULL) = (terminal_reason IS NULL)
        AND (released_at IS NULL OR (finished_at IS NOT NULL
             AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL))
        AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL)),
    CONSTRAINT response_job_attempts_job_id_fkey FOREIGN KEY (job_id, workspace_id)
        REFERENCES public.response_jobs(id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT response_job_attempts_workspace_id_fkey FOREIGN KEY (workspace_id)
        REFERENCES public.workspaces(id) ON DELETE RESTRICT
);
CREATE INDEX idx_response_job_attempts_workspace_unreleased
    ON public.response_job_attempts (workspace_id) WHERE released_at IS NULL;
CREATE UNIQUE INDEX uq_response_job_attempts_unreleased
    ON public.response_job_attempts (job_id) WHERE released_at IS NULL;
CREATE TRIGGER retained_no_truncate BEFORE TRUNCATE ON public.response_job_attempts
FOR EACH STATEMENT EXECUTE FUNCTION public.reject_retained_evidence_change();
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
CREATE TRIGGER trg_response_job_attempts_guard BEFORE UPDATE ON public.response_job_attempts
FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_job_attempt();
"""


def _earlier(revision_id: str):
    return op.get_context().script.get_revision(revision_id).module


def downgrade() -> None:
    """Refuse while a response job exists, then restore the empty columns and tables.

    Raises:
        RuntimeError: A response job exists.
    """
    exists = op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM response_jobs) "
        "OR EXISTS (SELECT 1 FROM jobs WHERE kind = :kind)"
    ), {"kind": _KIND}).scalar_one()
    if exists:
        raise RuntimeError(
            "Response jobs keep their state on their jobs;"
            " restore a verified backup instead of downgrading"
        )
    op.execute("DROP TRIGGER trg_jobs_response_outcome ON public.jobs")
    op.execute("DROP TRIGGER trg_response_jobs_outcome ON public.response_jobs")
    op.execute("DROP FUNCTION public.fermplot_check_response_job_outcome()")
    op.execute("DROP TRIGGER trg_response_jobs_guard ON public.response_jobs")
    op.execute("DROP FUNCTION public.fermplot_guard_response_job()")
    op.drop_constraint("response_jobs_job_fkey", "response_jobs", type_="foreignkey")
    op.drop_constraint("chk_response_jobs_result", "response_jobs", type_="check")
    op.drop_constraint("chk_response_jobs_dependencies", "response_jobs", type_="check")
    op.drop_index("idx_response_jobs_dependency", table_name="response_jobs")
    op.execute(_OLD_COLUMNS)
    for name, condition in _OLD_CHECKS.items():
        op.create_check_constraint(name, "response_jobs", condition)
    op.create_index(
        "idx_response_jobs_dependency",
        "response_jobs",
        ["workspace_id", "experiment_id", "dependency_digest", "admission_order"],
    )
    op.create_index(
        "idx_response_jobs_workspace_state", "response_jobs", ["workspace_id", "state", "created_at"]
    )
    op.execute(_OLD_RESULT_ORDER)
    count = _earlier("response_count_20261107_01")
    op.execute(count._guard("", count._CLAIM_ONLY))
    op.execute(
        "CREATE TRIGGER trg_response_jobs_guard BEFORE UPDATE ON public.response_jobs "
        "FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_job()"
    )
    op.execute(_OLD_DEPENDENCY_GUARD)
    reasons = ", ".join(f"'{code}'" for code in ("published", *_OLD_FAILURE_CODES))
    op.execute(_OLD_ATTEMPTS.replace("REASONS", reasons))
