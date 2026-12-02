"""Move the ingestion queue onto the jobs table.

Each queued generation gets a ``jobs`` row with its id. The generation keeps its steps,
failure envelope, result and outcome; its attempt count, attempt limit, due time, lease
and whether an attempt is running now live on the job. A queued generation's status is
``pending`` until its job ends, so ``running`` is stored only for a generation run inline.

- A generation gets a job when it carries a worker payload or is ``pending``. A
  generation run inline, with no payload, has none and keeps its status.
- ``pending``, and ``running`` under a live lease, become ``queued`` with their attempt
  count, held one below the limit so each gets at least one more claim: the worker that
  ran it stops for the deploy. A ``running`` generation becomes ``pending`` with the
  failure kind a lapsed lease would leave. A running remap, whose limit is one, also gets
  one more claim, where a lapsed lease would dead-letter it: the deploy, not a failure,
  ended its attempt, which committed nothing. ``completed`` and ``superseded`` become
  ``succeeded``; ``dead_letter`` and ``failed`` become ``failed`` with the generation's
  failure code.
- A ``running`` generation whose lease had run out before the deploy keeps its claim on
  a ``running`` job with its attempt count, so the reaper's first pass recovers it as it
  recovers any lapsed lease: requeued after its backoff while attempts remain, and
  otherwise, as for a remap, dead-lettered with ``attempt_lease_expired``.
- The job's principal is the one on the receipt that named the generation, or a
  service principal of nil id when no receipt names it, with credential kind
  ``development``. A migrated job names no receipt.

A constraint trigger keeps each ingestion job in its generation's workspace and in flight
exactly while the generation is ``pending``, and refuses to delete the job of a
``pending`` generation; the copied rows are checked against it before the revision
commits. Deleting a generation deletes its job. The status guard lists the moves that
remain.

Alpha needs no corpus reload. Downgrade refuses while any ingestion job exists, because
the attempt history now lives on the jobs, and otherwise restores the empty columns.

Revision ID: ingestion_job_kind_20261122_01
Revises: gas_flow_kinds_20261130_01
Create Date: 2026-11-22
"""

import sqlalchemy as sa
from alembic import op

revision = "ingestion_job_kind_20261122_01"
down_revision = "gas_flow_kinds_20261130_01"
branch_labels = None
depends_on = None

_KIND = "ingestion"
_LEASE_TRIGGER = "trg_ingestion_jobs_lease_requires_running"
_LEASE_FUNCTION = "fermplot_check_ingestion_job_lease_release"
_STATUS_GUARD_REVISION = "ingest_status_guard_20261107_01"
_MOVED = (
    "job_attempt",
    "lease_owner",
    "lease_token",
    "claimed_at",
    "lease_expires_at",
    "heartbeat_at",
    "available_at",
    "max_attempts",
    "terminal_failure",
)
_MOVES = (
    ("pending", "running"),
    ("pending", "completed"),
    ("pending", "superseded"),
    ("pending", "dead_letter"),
    ("running", "completed"),
    ("running", "failed"),
    ("running", "superseded"),
    ("failed", "pending"),
    ("dead_letter", "pending"),
    ("completed", "superseded"),
    ("dead_letter", "superseded"),
    ("failed", "superseded"),
)

_JOBS = """
WITH generation AS (
    SELECT g.*, s.workspace_id,
           CASE WHEN g.status = 'running' AND g.lease_expires_at <= statement_timestamp()
                THEN 'running'
                ELSE CASE g.status WHEN 'pending' THEN 'queued'
                         WHEN 'running' THEN 'queued'
                         WHEN 'completed' THEN 'succeeded'
                         WHEN 'superseded' THEN 'succeeded'
                         ELSE 'failed' END END AS state,
           (SELECT last_value FROM public.jobs_enqueue_order_seq)
               + row_number() OVER (ORDER BY g.created_at, g.id) AS enqueue_order
    FROM public.ingestion_jobs AS g
    JOIN public.data_sources AS s ON s.id = g.data_source_id
    WHERE g.status = 'pending' OR g.step_details ? 'worker'
)
INSERT INTO public.jobs (
    id, workspace_id, kind, state, max_attempts, attempt_count, enqueue_order, run_after,
    principal_id, principal_type, actor_name, credential_kind, error_code, created_at,
    finished_at, lease_owner, lease_token, claimed_at, lease_expires_at
)
SELECT g.id, g.workspace_id, :kind, g.state, g.max_attempts,
       CASE WHEN g.state = 'queued' THEN least(g.job_attempt, g.max_attempts - 1)
            WHEN g.state = 'running' THEN least(greatest(g.job_attempt, 1), g.max_attempts)
            ELSE least(g.job_attempt, g.max_attempts) END,
       g.enqueue_order, g.available_at,
       coalesce(receipt.principal_id, '00000000-0000-0000-0000-000000000000'),
       coalesce(receipt.principal_type, 'service'),
       coalesce(g.actor, 'ingestion-worker'), 'development',
       CASE WHEN g.state = 'failed'
            THEN left(coalesce(g.error_detail->>'code', 'ingestion_worker_failed'), 48) END,
       g.created_at,
       CASE WHEN g.state NOT IN ('queued', 'running')
            THEN coalesce(g.completed_at, g.updated_at) END,
       CASE WHEN g.state = 'running' THEN left(g.lease_owner, 64) END,
       CASE WHEN g.state = 'running' THEN g.lease_token END,
       -- chk_jobs_deadlines wants the lease after the claim; a zero-second lease had none.
       CASE WHEN g.state = 'running'
            THEN least(g.claimed_at, g.lease_expires_at - interval '1 millisecond') END,
       CASE WHEN g.state = 'running' THEN g.lease_expires_at END
FROM generation AS g
LEFT JOIN LATERAL (
    SELECT r.principal_id, r.principal_type
    FROM public.command_receipts AS r
    WHERE r.result_id = g.id AND r.workspace_id = g.workspace_id
    ORDER BY r.committed_at, r.id
    LIMIT 1
) AS receipt ON true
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

_AGREEMENT = f"""
CREATE FUNCTION public.fermplot_check_ingestion_job() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    subject uuid;
    job_state text;
    job_workspace uuid;
    generation_status text;
    source_workspace uuid;
    has_job boolean;
    has_generation boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        subject := OLD.id;
    ELSE
        subject := NEW.id;
    END IF;
    SELECT state, workspace_id INTO job_state, job_workspace
    FROM public.jobs WHERE id = subject AND kind = '{_KIND}';
    has_job := FOUND;
    SELECT g.status, s.workspace_id INTO generation_status, source_workspace
    FROM public.ingestion_jobs AS g
    JOIN public.data_sources AS s ON s.id = g.data_source_id
    WHERE g.id = subject;
    has_generation := FOUND;
    IF NOT has_job THEN
        IF TG_OP = 'DELETE' AND has_generation AND generation_status = 'pending' THEN
            RAISE EXCEPTION 'ingestion generation % is pending and its job was deleted', subject
                USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    IF NOT has_generation THEN
        RAISE EXCEPTION 'ingestion job % has no generation', subject
            USING ERRCODE = '23514';
    END IF;
    IF job_workspace IS DISTINCT FROM source_workspace THEN
        RAISE EXCEPTION 'ingestion job % is not in its source''s workspace', subject
            USING ERRCODE = '23514';
    END IF;
    IF (job_state IN ('queued', 'running')) IS DISTINCT FROM (generation_status = 'pending') THEN
        RAISE EXCEPTION 'ingestion job % is % while its generation is %',
            subject, job_state, generation_status
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER trg_ingestion_jobs_job
AFTER INSERT OR UPDATE OF status ON public.ingestion_jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_ingestion_job();
CREATE CONSTRAINT TRIGGER trg_jobs_ingestion
AFTER INSERT OR UPDATE OF state, workspace_id ON public.jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (NEW.kind = '{_KIND}')
EXECUTE FUNCTION public.fermplot_check_ingestion_job();
CREATE CONSTRAINT TRIGGER trg_jobs_ingestion_deleted
AFTER DELETE ON public.jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (OLD.kind = '{_KIND}')
EXECUTE FUNCTION public.fermplot_check_ingestion_job();

CREATE FUNCTION public.fermplot_drop_ingestion_job() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM public.jobs WHERE id = OLD.id AND kind = '{_KIND}';
    RETURN NULL;
END $$;
CREATE TRIGGER trg_ingestion_jobs_drop_job AFTER DELETE ON public.ingestion_jobs
FOR EACH ROW EXECUTE FUNCTION public.fermplot_drop_ingestion_job();
"""


def _status_guard(moves: tuple[tuple[str, str], ...]) -> str:
    pairs = ", ".join(f"('{source}', '{target}')" for source, target in moves)
    return f"""
    CREATE OR REPLACE FUNCTION public.fermplot_guard_ingestion_job_status() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF (OLD.status, NEW.status) NOT IN ({pairs}) THEN
            RAISE EXCEPTION 'ingestion job % cannot move from % to %', OLD.id, OLD.status,
                NEW.status USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END $$;
    """


def upgrade() -> None:
    """Give each queued generation its job, then drop what the job now holds."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP TRIGGER {_LEASE_TRIGGER} ON public.ingestion_jobs")
    op.execute(f"DROP FUNCTION public.{_LEASE_FUNCTION}()")
    bind = op.get_bind()
    bind.execute(sa.text(_JOBS), {"kind": _KIND})
    bind.execute(sa.text(_ENQUEUE_ORDER))
    op.execute(
        "UPDATE public.ingestion_jobs SET status = 'pending', failure_kind = 'expired_lease' "
        "WHERE status = 'running' "
        "AND EXISTS (SELECT 1 FROM public.jobs WHERE jobs.id = ingestion_jobs.id)"
    )
    op.execute(_status_guard(_MOVES))
    # The copy queues deferred checks on both tables; ALTER TABLE refuses while any wait.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.drop_constraint("chk_ingestion_jobs_attempts_nonnegative", "ingestion_jobs", type_="check")
    op.drop_constraint("chk_ingestion_jobs_lease_fields_together", "ingestion_jobs", type_="check")
    op.drop_index("idx_ingestion_jobs_claim", table_name="ingestion_jobs")
    for column in _MOVED:
        op.drop_column("ingestion_jobs", column)
    op.execute(_AGREEMENT)
    # A constraint trigger judges only rows written after it exists, so this write puts
    # every generation, and with it every copied job, before it.
    op.execute("UPDATE public.ingestion_jobs SET status = status")
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")


_OLD_COLUMNS = """
ALTER TABLE public.ingestion_jobs
    ADD COLUMN job_attempt integer DEFAULT 0 NOT NULL,
    ADD COLUMN lease_owner character varying(255),
    ADD COLUMN lease_token uuid,
    ADD COLUMN claimed_at timestamp with time zone,
    ADD COLUMN lease_expires_at timestamp with time zone,
    ADD COLUMN heartbeat_at timestamp with time zone,
    ADD COLUMN available_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    ADD COLUMN max_attempts integer DEFAULT 5 NOT NULL,
    ADD COLUMN terminal_failure boolean DEFAULT false NOT NULL,
    ADD CONSTRAINT chk_ingestion_jobs_attempts_nonnegative
        CHECK (job_attempt >= 0 AND max_attempts > 0),
    ADD CONSTRAINT chk_ingestion_jobs_lease_fields_together
        CHECK ((lease_owner IS NULL) = (lease_token IS NULL)
               AND (lease_owner IS NULL) = (lease_expires_at IS NULL)
               AND (lease_owner IS NULL) = (heartbeat_at IS NULL));
CREATE INDEX idx_ingestion_jobs_claim
    ON public.ingestion_jobs (status, available_at, created_at);
"""

_OLD_LEASE_TRIGGER = f"""
CREATE FUNCTION public.{_LEASE_FUNCTION}()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    final_status text;
    final_owner text;
BEGIN
    SELECT status, lease_owner INTO final_status, final_owner
    FROM public.ingestion_jobs WHERE id = NEW.id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF final_owner IS NOT NULL AND final_status <> 'running' THEN
        RAISE EXCEPTION
            'ingestion job % still holds a lease in status %',
            NEW.id, final_status
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER {_LEASE_TRIGGER}
AFTER INSERT OR UPDATE OF status, lease_owner ON public.ingestion_jobs
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.{_LEASE_FUNCTION}();
"""


def downgrade() -> None:
    """Restore the queue columns on generations, once no ingestion job exists.

    Raises:
        RuntimeError: Ingestion jobs exist, and their attempt history would be lost.
    """
    bind = op.get_bind()
    count = bind.execute(
        sa.text("SELECT count(*) FROM public.jobs WHERE kind = :kind"), {"kind": _KIND}
    ).scalar_one()
    if count:
        raise RuntimeError(
            f"{count} ingestion jobs exist; downgrading would discard their attempts"
        )
    op.execute("DROP TRIGGER trg_ingestion_jobs_drop_job ON public.ingestion_jobs")
    op.execute("DROP FUNCTION public.fermplot_drop_ingestion_job()")
    op.execute("DROP TRIGGER trg_jobs_ingestion_deleted ON public.jobs")
    op.execute("DROP TRIGGER trg_jobs_ingestion ON public.jobs")
    op.execute("DROP TRIGGER trg_ingestion_jobs_job ON public.ingestion_jobs")
    op.execute("DROP FUNCTION public.fermplot_check_ingestion_job()")
    earlier = op.get_context().script.get_revision(_STATUS_GUARD_REVISION).module
    op.execute(_status_guard(earlier._INGESTION_JOB))
    op.execute(_OLD_COLUMNS)
    op.execute(_OLD_LEASE_TRIGGER)
