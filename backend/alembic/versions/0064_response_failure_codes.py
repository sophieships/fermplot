"""Close the response job failure codes and attempt reasons, and drop queued to failed.

``response_jobs.failure_code`` gains the CHECK its one writer already obeys: every code
is a ``ResponseFailureCode``. ``response_job_attempts.terminal_reason`` is ``published``
or one of those codes. Each CHECK is added ``NOT VALID`` and then validated, so the
validation scan takes only a share lock; a stored value outside the set blocks the
upgrade. The job guard no longer allows ``queued`` to ``failed``, which no writer makes,
so the trigger allows exactly the moves ``RESPONSE_JOB`` declares.

Revision ID: response_failure_20261107_01
Revises: artifact_attempt_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "response_failure_20261107_01"
down_revision = "artifact_attempt_20261107_01"
branch_labels = None
depends_on = None

_FAILURE_CHECK = "chk_response_jobs_failure_code"
_REASON_CHECK = "chk_response_job_attempts_reason"
_CODES = (
    "authority_revoked",
    "busy_contention",
    "cancelled",
    "capability_disabled",
    "catalogue_changed",
    "child_identity_mismatch",
    "child_start_failed",
    "deadline_exceeded",
    "dependencies_changed",
    "fence_missing",
    "implementation_changed",
    "internal_error",
    "lease_expired",
    "lease_lost",
    "plan_changed",
    "publication_fence_failed",
    "response_retired",
    "spec_version_stale",
    "sql_deadline_exceeded",
    "storage_refused",
    "supervisor_lost",
    "worker_stopped",
)

_GUARD = """
CREATE OR REPLACE FUNCTION public.fermplot_guard_response_job() RETURNS trigger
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
           (OLD.state = 'queued' AND NEW.state IN (QUEUED_TARGETS))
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
"""


def _closed(table: str, name: str, column: str, values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in values)
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({members})) NOT VALID"
    )
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def upgrade() -> None:
    """Add and validate both CHECKs and drop ``queued`` to ``failed`` from the job guard."""
    _closed("response_jobs", _FAILURE_CHECK, "failure_code", _CODES)
    _closed("response_job_attempts", _REASON_CHECK, "terminal_reason", ("published", *_CODES))
    op.execute(_GUARD.replace("QUEUED_TARGETS", "'queued', 'running', 'cancelled'"))


def downgrade() -> None:
    """Restore the 0023 job guard and drop both CHECKs."""
    op.execute(_GUARD.replace("QUEUED_TARGETS", "'queued', 'running', 'failed', 'cancelled'"))
    op.drop_constraint(_REASON_CHECK, "response_job_attempts", type_="check")
    op.drop_constraint(_FAILURE_CHECK, "response_jobs", type_="check")
