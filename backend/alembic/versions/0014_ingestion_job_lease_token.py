"""Fence ingestion attempts with a lease token and encode the lifecycle in the schema.

Revision ID: lease_token_20260904_01
Revises: dup_ts_index_20260904_01
Create Date: 2026-09-04

``lease_token`` identifies one attempt, not one worker. A worker that lost its
lease and a worker that reclaimed the job share the same ``lease_owner`` string
whenever a process is restarted under its old identity, so ownership alone cannot
tell a live attempt from a stale one. Every heartbeat, progress write, and the
terminal publication compares the token as well as the owner, and a write that
matches no row means the attempt no longer owns the job.

A running row that already holds a lease is backfilled with a fresh token so
every live attempt is fenced from the moment this revision lands.

The two lineage triggers move from ``FOR SHARE`` to ``FOR KEY SHARE`` on the job
row. ``FOR SHARE`` conflicts with the plain ``UPDATE`` a heartbeat or a progress
write issues, so every raw and normalized measurement insert pinned the job row
for the whole scientific transaction and no separate session could renew the
lease behind it — the visibility gap #639 records. Both triggers only require
the job row to survive with the ``data_source_id`` they read. ``FOR KEY SHARE``
still blocks the row's deletion, and ``trg_ingestion_jobs_immutable_source``
raises ``23514`` on any attempt to move a job to another source, which is
stronger than a row lock. The partial index ``uq_ingestion_jobs_active_source``
makes no column a key column: PostgreSQL treats a unique index as key-bearing
only when it has no predicate.

Four lifecycle rules move into the database, where direct SQL cannot get around
them (#659, docs/contracts/ingestion-worker.md). Three hold of every single row
write and are check constraints:

- ``status`` is one of pending, running, completed, failed, superseded,
  dead_letter.
- The four lease fields are set together or not at all.
- completed, failed and dead_letter carry a completion time.

The fourth — only a running job carries a lease — holds of what a transaction
commits, not of every statement inside it. An attempt that keeps its job
attached to the scientific session writes the terminal status from
``IngestionPipeline`` and clears the lease from ``IngestionWorker`` one statement
later, so a check constraint would reject a transition the worker completes
correctly. ``trg_ingestion_jobs_lease_requires_running`` is therefore a
``DEFERRABLE INITIALLY DEFERRED`` constraint trigger that re-reads the row at
commit; the state a transaction leaves behind is what it judges.

Two rules the worker contract implies are deliberately left unenforced:

- A running job is **not** required to carry a lease. ``IngestionPipeline`` run
  directly, as ``app/db/corpus/loader.py`` runs it, creates a running job with no
  lease and no expiry, and that absent expiry is what keeps an inline run
  invisible to ``reap_expired_leases``.
- ``superseded`` is **not** required to carry a ``completed_at``.
  ``_replace_canonical_generation`` supersedes a prior generation without
  touching its ``completed_at``, and writing one now would replace the time that
  generation actually finished.

The cleanup ahead of the constraints is set-based and loses no recorded value:

- A lease on a row that is not running is cleared; it is bookkeeping from an
  attempt that already ended.
- A running row with an owner gets a fresh ``lease_token``, and a
  ``lease_expires_at`` of now when it has none, so the reaper can recover it.
- A running row with no owner drops its half-written lease fields.
- A terminal row with no ``completed_at`` takes ``updated_at``, else ``created_at``.
- A status outside the vocabulary becomes ``failed`` and the original is kept in
  ``error_detail->>'pre_lease_token_status'``. The count is logged.

The downgrade exists for disposable migration tests, not for durable databases.
"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "lease_token_20260904_01"
down_revision = "dup_ts_index_20260904_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_STATUSES = ("pending", "running", "completed", "failed", "superseded", "dead_letter")
_TERMINAL_WITH_COMPLETION = ("completed", "failed", "dead_letter")

_STATUS_CHECK = "chk_ingestion_jobs_status"
_LEASE_FIELDS_CHECK = "chk_ingestion_jobs_lease_fields_together"
_COMPLETED_AT_CHECK = "chk_ingestion_jobs_terminal_completed_at"
_LEASE_RUNNING_TRIGGER = "trg_ingestion_jobs_lease_requires_running"
_LEASE_RUNNING_FUNCTION = "fermplot_check_ingestion_job_lease_release"


_RAW_LINEAGE_BODY = """
        DECLARE
            job_source_id uuid;
        BEGIN
            SELECT data_source_id INTO job_source_id
            FROM public.ingestion_jobs WHERE id = NEW.job_id
            {lock};
            IF job_source_id IS DISTINCT FROM NEW.data_source_id THEN
                RAISE EXCEPTION 'raw measurement job and source disagree'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        """

_NORMALIZED_LINEAGE_BODY = """
        DECLARE
            raw_job_id uuid;
            raw_source_id uuid;
            job_source_id uuid;
            mapping_source_id uuid;
        BEGIN
            SELECT job_id, data_source_id
            INTO raw_job_id, raw_source_id
            FROM public.measurements_raw
            WHERE id = NEW.raw_measurement_id
            FOR SHARE;

            SELECT data_source_id INTO job_source_id
            FROM public.ingestion_jobs WHERE id = NEW.job_id
            {lock};

            IF raw_job_id IS DISTINCT FROM NEW.job_id
               OR raw_source_id IS DISTINCT FROM NEW.data_source_id
               OR job_source_id IS DISTINCT FROM NEW.data_source_id THEN
                RAISE EXCEPTION 'normalized measurement lineage disagrees'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.metric_mapping_id IS NOT NULL THEN
                SELECT data_source_id INTO mapping_source_id
                FROM public.metric_mappings WHERE id = NEW.metric_mapping_id
                FOR SHARE;
                IF mapping_source_id IS DISTINCT FROM NEW.data_source_id THEN
                    RAISE EXCEPTION 'normalized mapping belongs to another source'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        """


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _replace_lineage_functions(job_lock: str) -> None:
    """Rewrite both lineage triggers with one row-lock strength on the job row."""
    for name, body in (
        ("fermplot_check_raw_measurement_lineage", _RAW_LINEAGE_BODY),
        ("fermplot_check_normalized_measurement_lineage", _NORMALIZED_LINEAGE_BODY),
    ):
        op.execute(
            f"CREATE OR REPLACE FUNCTION public.{name}() RETURNS trigger"
            " LANGUAGE plpgsql AS $$"
            + body.format(lock=job_lock)
            + "$$"
        )


def _create_lease_release_trigger() -> None:
    """Refuse, at commit, a job row that still carries a lease it is not running."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.{_LEASE_RUNNING_FUNCTION}()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            final_status text;
            final_owner text;
        BEGIN
            -- Re-read rather than trust NEW: a deferred trigger fires once per
            -- statement with that statement's row version, and the transition
            -- being judged spans two of them.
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
        $$
        """
    )
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER {_LEASE_RUNNING_TRIGGER}
        AFTER INSERT OR UPDATE OF status, lease_owner ON public.ingestion_jobs
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.{_LEASE_RUNNING_FUNCTION}()
        """
    )


def _fold_unknown_statuses() -> None:
    """Fold statuses outside the vocabulary to failed, keeping the original."""
    folded = (
        op.get_bind()
        .execute(
            sa.text(
                f"""
                UPDATE ingestion_jobs
                SET error_detail = COALESCE(error_detail, '{{}}'::jsonb)
                    || jsonb_build_object('pre_lease_token_status', status),
                    status = 'failed',
                    completed_at = COALESCE(completed_at, updated_at, created_at)
                WHERE status NOT IN ({_quoted(_STATUSES)})
                RETURNING id
                """
            )
        )
        .all()
    )
    if folded:
        logger.warning(
            "Ingestion lifecycle cleanup: folded %d job(s) with an unknown status "
            "to failed; the original is in error_detail.pre_lease_token_status",
            len(folded),
        )


def _clean_lifecycle_rows() -> None:
    """Make every existing row satisfy the four lifecycle constraints."""
    _fold_unknown_statuses()
    op.execute(
        """
        UPDATE ingestion_jobs
        SET lease_owner = NULL,
            lease_token = NULL,
            lease_expires_at = NULL,
            heartbeat_at = NULL
        WHERE status <> 'running'
          AND (
            lease_owner IS NOT NULL
            OR lease_expires_at IS NOT NULL
            OR heartbeat_at IS NOT NULL
          )
        """
    )
    op.execute(
        """
        UPDATE ingestion_jobs
        SET lease_token = COALESCE(lease_token, gen_random_uuid()),
            lease_expires_at = COALESCE(lease_expires_at, CURRENT_TIMESTAMP),
            heartbeat_at = COALESCE(heartbeat_at, claimed_at, created_at)
        WHERE status = 'running' AND lease_owner IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE ingestion_jobs
        SET lease_token = NULL,
            lease_expires_at = NULL,
            heartbeat_at = NULL
        WHERE status = 'running' AND lease_owner IS NULL
        """
    )
    op.execute(
        f"""
        UPDATE ingestion_jobs
        SET completed_at = COALESCE(completed_at, updated_at, created_at)
        WHERE status IN ({_quoted(_TERMINAL_WITH_COMPLETION)})
          AND completed_at IS NULL
        """
    )


def upgrade() -> None:
    """Add the attempt lease token and constrain the ingestion job lifecycle."""
    op.add_column(
        "ingestion_jobs",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True)),
    )
    _clean_lifecycle_rows()
    op.create_check_constraint(
        _STATUS_CHECK,
        "ingestion_jobs",
        f"status IN ({_quoted(_STATUSES)})",
    )
    op.create_check_constraint(
        _LEASE_FIELDS_CHECK,
        "ingestion_jobs",
        "(lease_owner IS NULL) = (lease_token IS NULL)"
        " AND (lease_owner IS NULL) = (lease_expires_at IS NULL)"
        " AND (lease_owner IS NULL) = (heartbeat_at IS NULL)",
    )
    op.create_check_constraint(
        _COMPLETED_AT_CHECK,
        "ingestion_jobs",
        f"status NOT IN ({_quoted(_TERMINAL_WITH_COMPLETION)})"
        " OR completed_at IS NOT NULL",
    )
    _create_lease_release_trigger()
    _replace_lineage_functions("FOR KEY SHARE")


def downgrade() -> None:
    """Remove the lifecycle rules and the lease token from a disposable database."""
    _replace_lineage_functions("FOR SHARE")
    op.execute(f"DROP TRIGGER {_LEASE_RUNNING_TRIGGER} ON public.ingestion_jobs")
    op.execute(f"DROP FUNCTION public.{_LEASE_RUNNING_FUNCTION}()")
    for name in (
        _COMPLETED_AT_CHECK,
        _LEASE_FIELDS_CHECK,
        _STATUS_CHECK,
    ):
        op.drop_constraint(name, "ingestion_jobs", type_="check")
    op.drop_column("ingestion_jobs", "lease_token")
