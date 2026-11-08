"""Let only the claim change a response job's attempt count.

The job guard pinned ``attempt_count`` only on a move into ``running``, so a requeue,
cancel or failure could raise it and the next claim would number an attempt the
attempt-number CHECK refuses. Every update other than ``queued`` to ``running`` now
keeps the count.

Revision ID: response_count_20261107_01
Revises: recompute_live_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "response_count_20261107_01"
down_revision = "recompute_live_20261107_01"
branch_labels = None
depends_on = None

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
    IF COUNT_FLOOR(OLD.cancel_requested_at IS NOT NULL
           AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at)
       OR NOT (
           (OLD.state = 'queued' AND NEW.state IN ('queued', 'running', 'cancelled'))
           OR (OLD.state = 'running' AND NEW.state IN ('running', 'queued',
                                                       'succeeded', 'failed',
                                                       'cancelled'))
       )
       COUNT_RULES THEN
        RAISE EXCEPTION 'invalid response job transition % -> %', OLD.state,
            NEW.state USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""

_CLAIM_ONLY = """
       OR (OLD.state = 'queued' AND NEW.state = 'running'
           AND NEW.attempt_count <> OLD.attempt_count + 1)
       OR (NOT (OLD.state = 'queued' AND NEW.state = 'running')
           AND NEW.attempt_count <> OLD.attempt_count)"""

_INTO_RUNNING = """
       OR (OLD.state = 'queued' AND NEW.state = 'running'
           AND NEW.attempt_count <> OLD.attempt_count + 1)
       OR (OLD.state <> 'queued' AND NEW.state = 'running'
           AND NEW.attempt_count <> OLD.attempt_count)"""


def _guard(floor: str, rules: str) -> str:
    return _GUARD.replace("COUNT_FLOOR", floor).replace("COUNT_RULES", rules.strip())


def upgrade() -> None:
    """Keep the attempt count on every job update but the claim."""
    op.execute(_guard("", _CLAIM_ONLY))


def downgrade() -> None:
    """Restore the guard that pins the count only on a move into ``running``."""
    op.execute(_guard("NEW.attempt_count < OLD.attempt_count\n       OR ", _INTO_RUNNING))
