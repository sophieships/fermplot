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

The downgrade exists for disposable migration tests, not for durable databases.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "lease_token_20260904_01"
down_revision = "dup_ts_index_20260904_01"
branch_labels = None
depends_on = None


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


def upgrade() -> None:
    """Add the attempt lease token and fence every live attempt."""
    op.add_column(
        "ingestion_jobs",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True)),
    )
    op.execute(
        """
        UPDATE ingestion_jobs
        SET lease_token = gen_random_uuid()
        WHERE status = 'running' AND lease_owner IS NOT NULL
        """
    )
    _replace_lineage_functions("FOR KEY SHARE")


def downgrade() -> None:
    """Remove the attempt lease token from a disposable database."""
    _replace_lineage_functions("FOR SHARE")
    op.drop_column("ingestion_jobs", "lease_token")
