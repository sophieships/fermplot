"""Move artifact materialization onto the jobs table.

Every materialization request gets a ``jobs`` row with its id. The request keeps what it
prepares and publishes; its state, attempts, outcome, cancellation, receipt and
initiating credential now live on the job. The attempt table and its guard go.

- ``queued`` stays ``queued``. ``running`` returns to ``queued`` with its attempt count,
  because the worker that ran it stops for the deploy. A ``running`` request whose
  cancellation was requested ends ``cancelled``, and one already at its attempt limit
  ends ``failed`` with ``lease_expired``.
- A terminal request keeps its state, finish time, cancel request and failure code;
  the retired code ``supervisor_lost`` becomes ``lease_expired``.
- A preparation slot an attempt still held is released.

A request admitted by a delegated credential has no valid job and blocks the upgrade;
the routes have never queued one. Alpha needs no corpus reload. Downgrade refuses while
any request exists, because the attempt history is gone, and otherwise restores the
empty tables.

Revision ID: artifact_job_kind_20261116_01
Revises: jobs_table_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "artifact_job_kind_20261116_01"
down_revision = "jobs_table_20261116_01"
branch_labels = None
depends_on = None

_REQUESTS = "artifact_materialization_requests"
_ATTEMPTS = "artifact_materialization_attempts"
_ADMISSIONS = "scientific_preparation_admissions"
_KIND = "artifact_materialization"
_MAX_ATTEMPTS = 3
_AUTHORITY = (
    "principal_id, principal_type, actor_name, credential_kind, session_id, "
    "credential_expires_at, api_key_fingerprint"
)
_MOVED = (
    "state", "failure_code", "attempt_count", "control_revision", "cancel_requested_at",
    "finished_at", "receipt_id", *_AUTHORITY.split(", "),
)
_IN_FLIGHT = "r.state = 'running' OR (r.state = 'queued' AND r.attempt_count >= :limit)"

_JOBS = f"""
INSERT INTO jobs (
    id, workspace_id, kind, dedupe_key, max_attempts, attempt_count, control_revision,
    receipt_id, {_AUTHORITY}, created_at, run_after, state, cancel_requested_at,
    error_code, finished_at
)
SELECT r.id, r.workspace_id, :kind, r.target_version_id::text, :limit, r.attempt_count,
       r.control_revision - 1, r.receipt_id, {_AUTHORITY}, r.created_at, r.created_at,
       CASE WHEN NOT ({_IN_FLIGHT}) THEN r.state
            WHEN r.cancel_requested_at IS NOT NULL THEN 'cancelled'
            WHEN r.attempt_count >= :limit THEN 'failed'
            ELSE 'queued' END,
       r.cancel_requested_at,
       CASE WHEN r.failure_code = 'supervisor_lost' THEN 'lease_expired'
            WHEN ({_IN_FLIGHT}) AND r.cancel_requested_at IS NULL
                 AND r.attempt_count >= :limit THEN 'lease_expired'
            ELSE r.failure_code END,
       CASE WHEN ({_IN_FLIGHT})
                 AND (r.cancel_requested_at IS NOT NULL OR r.attempt_count >= :limit)
            THEN CURRENT_TIMESTAMP ELSE r.finished_at END
FROM {_REQUESTS} AS r
ORDER BY r.created_at, r.id
"""

_REQUEST_GUARD = """
CREATE OR REPLACE FUNCTION public.fermplot_guard_artifact_request() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'materialization request % is durable', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF to_jsonb(NEW) - 'materialization_id' IS DISTINCT FROM to_jsonb(OLD) - 'materialization_id'
    THEN
        RAISE EXCEPTION 'materialization request identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.materialization_id IS NOT NULL THEN
        RAISE EXCEPTION 'materialization request % is published', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""

_OUTCOME = f"""
CREATE FUNCTION public.fermplot_check_artifact_request_outcome() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.jobs AS j
        JOIN public.{_REQUESTS} AS r ON r.id = j.id
        WHERE j.id = NEW.id AND j.kind = '{_KIND}'
          AND (j.state = 'succeeded') = (r.materialization_id IS NOT NULL)
    ) AND (TG_TABLE_NAME <> 'jobs' OR EXISTS (SELECT 1 FROM public.jobs WHERE id = NEW.id))
    THEN
        RAISE EXCEPTION
            'materialization % is published exactly when its job succeeded', NEW.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER trg_artifact_requests_outcome
AFTER INSERT OR UPDATE OF materialization_id ON public.{_REQUESTS}
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_artifact_request_outcome();
CREATE CONSTRAINT TRIGGER trg_jobs_artifact_outcome
AFTER INSERT OR UPDATE OF state ON public.jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (NEW.kind = '{_KIND}')
EXECUTE FUNCTION public.fermplot_check_artifact_request_outcome();
"""


def upgrade() -> None:
    """Give each request its job, then drop what the job now holds."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_index(
        "idx_jobs_occupied",
        "jobs",
        ["workspace_id"],
        postgresql_where=sa.text("state = 'running' OR backend_pid IS NOT NULL"),
    )
    op.get_bind().execute(sa.text(_JOBS), {"kind": _KIND, "limit": _MAX_ATTEMPTS})
    op.execute(
        f"UPDATE {_ADMISSIONS} SET finished_at = CURRENT_TIMESTAMP WHERE finished_at IS NULL "
        f"AND id IN (SELECT admission_id FROM {_ATTEMPTS})"
    )
    op.drop_table(_ATTEMPTS)
    op.execute("DROP FUNCTION public.fermplot_guard_artifact_attempt()")
    for column in _MOVED:
        op.drop_column(_REQUESTS, column)
    op.create_check_constraint(
        "chk_artifact_requests_identity",
        _REQUESTS,
        "kind IN ('timeseries:v1', 'response_table:v1', 'kpi:v1', 'markdown:v1') "
        "AND request_digest ~ '^[0-9a-f]{64}$'",
    )
    op.create_foreign_key(
        "artifact_requests_job_fkey",
        _REQUESTS,
        "jobs",
        ["id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
    op.execute(_REQUEST_GUARD)
    op.execute(_OUTCOME)
    op.add_column(_ADMISSIONS, sa.Column("job_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "scientific_preparation_admissions_job_fkey",
        _ADMISSIONS,
        "jobs",
        ["job_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )


def _earlier(revision_id: str):
    return op.get_context().script.get_revision(revision_id).module


def downgrade() -> None:
    """Refuse while a request exists, then restore the empty request and attempt tables.

    Raises:
        RuntimeError: A materialization request exists.
    """
    if op.get_bind().execute(sa.text(f"SELECT count(*) FROM {_REQUESTS}")).scalar_one():
        raise RuntimeError(
            "Materialization requests keep their state on their jobs;"
            " restore a verified backup instead of downgrading"
        )
    op.drop_index("idx_jobs_occupied", table_name="jobs")
    op.drop_column(_ADMISSIONS, "job_id")
    op.execute("DROP TRIGGER trg_jobs_artifact_outcome ON public.jobs")
    op.drop_table(_REQUESTS)
    op.execute("DROP FUNCTION public.fermplot_check_artifact_request_outcome()")
    op.execute("DROP FUNCTION public.fermplot_guard_artifact_request()")
    # The tables are empty, so the revisions that built them rebuild them exactly.
    _earlier("artifact_graph_20260906_01")._create_control()
    _earlier("artifact_attempt_20261107_01").upgrade()
    op.execute(
        f"ALTER TABLE {_REQUESTS} ADD CONSTRAINT chk_artifact_requests_queued_uncancelled "
        "CHECK (state <> 'queued' OR cancel_requested_at IS NULL)"
    )
