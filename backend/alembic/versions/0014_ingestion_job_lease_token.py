"""Fence ingestion attempts with a lease token and encode the lifecycle in the schema.

Revision ID: lease_token_20260904_01
Revises: unit_resolution_20260904_01
Create Date: 2026-09-04

The design and what it guarantees are in docs/contracts/ingestion-worker.md,
"Attempt lease fence and independent progress amendment (2026-09-04)". Recorded
here are only the decisions a reader of this file could otherwise undo.

The lineage triggers take ``FOR KEY SHARE`` rather than ``FOR SHARE`` on the job
row so a heartbeat's plain ``UPDATE`` does not wait behind the whole scientific
transaction (#639). ``uq_ingestion_jobs_active_source`` gives that no help:
PostgreSQL treats a unique index as key-bearing only when it has neither a
predicate nor an expression, and that index is partial. What still refuses a
source change is ``trg_ingestion_jobs_immutable_source``, which raises ``23514``
outright.

``trg_ingestion_jobs_lease_requires_running`` is a ``DEFERRABLE INITIALLY
DEFERRED`` constraint trigger, not a check constraint, because
``IngestionWorker.run_job`` called directly — as ``CorrectionService`` calls it —
runs an attached attempt whose terminal status is flushed by ``IngestionPipeline``
one statement before ``_clear_lease`` releases the lease. The rule holds of what a
transaction commits.

Two rules the worker contract implies are deliberately not enforced. A running
job is not required to carry a lease: ``IngestionPipeline`` run directly, as
``app/db/corpus/loader.py`` runs it, creates a running job with no lease and no
expiry, and that absent expiry is what keeps an inline run invisible to
``reap_expired_leases``. ``superseded`` is not required to carry a
``completed_at``: ``_replace_canonical_generation`` supersedes a prior generation
without touching it, and writing one now would replace the time that generation
actually finished.

The cleanup runs before the rules and logs a count for every row it changes. It
gives each running row a lease the reaper can act on rather than clearing the
fields that make it reapable, because a running row with no ``lease_expires_at``
is claimable by nobody and blocks its source through
``uq_ingestion_jobs_active_source`` for good. Values it does discard are lease
bookkeeping from attempts that already ended; a status outside the vocabulary is
kept in ``error_detail->>'pre_lease_token_status'`` rather than discarded, and a
missing terminal ``completed_at`` is filled from ``updated_at`` or ``created_at``
and is therefore an approximation, not an observation.

A live attempt loses its lease when this revision lands: its token is replaced by
one no process knows, so its next fenced write fails and the reaper requeues it.

The downgrade exists for disposable migration tests, not for durable databases.
"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "lease_token_20260904_01"
down_revision = "unit_resolution_20260904_01"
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
    """Refuse at commit a job row that carries a lease while its status is not running."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.{_LEASE_RUNNING_FUNCTION}()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            final_status text;
            final_owner text;
        BEGIN
            -- Re-read rather than trust NEW: a deferred trigger queues one event
            -- per affected row per statement, carrying that statement's row
            -- version, and the transition being judged spans two statements.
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


ORPHANED_LEASE_OWNER = "pre-lease-token-orphan"


def _cleanup(what: str, statement: str) -> None:
    """Run one cleanup statement and log how many rows it changed."""
    changed = op.get_bind().execute(sa.text(f"{statement} RETURNING id")).all()
    if changed:
        logger.warning("Ingestion lifecycle cleanup: %s (%d row(s))", what, len(changed))


def _clean_lifecycle_rows() -> None:
    """Make every existing row satisfy the four lifecycle rules."""
    _cleanup(
        "folded an unknown status to failed, keeping the original in "
        "error_detail.pre_lease_token_status",
        f"""
        UPDATE ingestion_jobs
        SET error_detail = COALESCE(error_detail, '{{}}'::jsonb)
            || jsonb_build_object('pre_lease_token_status', status),
            status = 'failed',
            completed_at = COALESCE(completed_at, updated_at, created_at)
        WHERE status NOT IN ({_quoted(_STATUSES)})
        """,
    )
    _cleanup(
        "cleared a lease from a job that is not running",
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
        """,
    )
    _cleanup(
        "gave a running job a fenced lease the reaper can recover",
        """
        UPDATE ingestion_jobs
        SET lease_token = COALESCE(lease_token, gen_random_uuid()),
            lease_expires_at = COALESCE(lease_expires_at, CURRENT_TIMESTAMP),
            heartbeat_at = COALESCE(heartbeat_at, claimed_at, created_at)
        WHERE status = 'running' AND lease_owner IS NOT NULL
        """,
    )
    # An owner, not NULL lease fields: a running row with no lease_expires_at is
    # invisible to reap_expired_leases and unclaimable, and holds its source's
    # uq_ingestion_jobs_active_source slot for good.
    _cleanup(
        "adopted a half-written lease on a running job so the reaper can requeue it",
        f"""
        UPDATE ingestion_jobs
        SET lease_owner = '{ORPHANED_LEASE_OWNER}',
            lease_token = COALESCE(lease_token, gen_random_uuid()),
            lease_expires_at = COALESCE(lease_expires_at, CURRENT_TIMESTAMP),
            heartbeat_at = COALESCE(heartbeat_at, claimed_at, created_at)
        WHERE status = 'running'
          AND lease_owner IS NULL
          AND (lease_expires_at IS NOT NULL OR heartbeat_at IS NOT NULL)
        """,
    )
    _cleanup(
        "filled a terminal job's missing completed_at from updated_at or created_at",
        f"""
        UPDATE ingestion_jobs
        SET completed_at = COALESCE(completed_at, updated_at, created_at)
        WHERE status IN ({_quoted(_TERMINAL_WITH_COMPLETION)})
          AND completed_at IS NULL
        """,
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
