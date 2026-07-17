"""Repair and validate ingestion workspace snapshots.

Revision ID: 0013_ingestion_snapshot_repair
Revises: 0012_corpus_load_ledger
"""

from alembic import op

revision = "0013_ingestion_snapshot_repair"
down_revision = "0012_corpus_load_ledger"
branch_labels = None
depends_on = None

FUNCTION_NAME = "fermplot_check_ingestion_workspace_snapshot"
TRIGGER_NAME = "trg_ingestion_jobs_workspace_snapshot"
REPAIR_TABLE = "ingestion_workspace_snapshot_repairs"


def upgrade() -> None:
    """Backfill missing snapshots and validate future inserts and updates."""
    op.execute(
        f"""
        DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON ingestion_jobs;

        DO $repair_metric_history$
        BEGIN
            IF to_regclass(
                'public.corpus_metric_activation_changes'
            ) IS NULL THEN
                CREATE TABLE public.corpus_metric_activation_changes (
                    measurement_type_id uuid PRIMARY KEY
                        REFERENCES public.measurement_types(id) ON DELETE CASCADE
                );
                INSERT INTO public.corpus_metric_activation_changes (
                    measurement_type_id
                )
                SELECT id
                FROM public.measurement_types
                WHERE code IN (
                    'ph_online',
                    'do_percent',
                    'temperature_c',
                    'agitation_rpm',
                    'product_titer'
                )
                  AND is_active = false;
            END IF;
        END;
        $repair_metric_history$;

        CREATE TABLE {REPAIR_TABLE} (
            job_id uuid PRIMARY KEY
                REFERENCES ingestion_jobs(id) ON DELETE CASCADE,
            previous_step_details jsonb
        );

        INSERT INTO {REPAIR_TABLE} (job_id, previous_step_details)
        SELECT job.id, job.step_details
        FROM ingestion_jobs AS job
        JOIN data_sources AS source ON source.id = job.data_source_id
        WHERE source.workspace_id IS NOT NULL
          AND job.step_details ->> 'workspace_id' IS NULL
          AND job.step_details #>> '{{worker,workspace_id}}' IS NULL;

        UPDATE ingestion_jobs AS job
        SET step_details = jsonb_set(
            COALESCE(job.step_details, '{{}}'::jsonb),
            '{{workspace_id}}',
            to_jsonb(source.workspace_id::text),
            true
        )
        FROM data_sources AS source, {REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id
          AND source.id = job.data_source_id;

        CREATE OR REPLACE FUNCTION {FUNCTION_NAME}()
        RETURNS trigger AS $$
        DECLARE
            old_top_workspace_id text;
            old_worker_workspace_id text;
            new_top_workspace_id text;
            new_worker_workspace_id text;
            source_workspace_id text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                old_top_workspace_id := OLD.step_details ->> 'workspace_id';
                old_worker_workspace_id :=
                    OLD.step_details #>> '{{worker,workspace_id}}';
            END IF;
            new_top_workspace_id := NEW.step_details ->> 'workspace_id';
            new_worker_workspace_id :=
                NEW.step_details #>> '{{worker,workspace_id}}';

            IF TG_OP = 'UPDATE'
               AND (
                   old_top_workspace_id IS DISTINCT FROM new_top_workspace_id
                   OR old_worker_workspace_id
                       IS DISTINCT FROM new_worker_workspace_id
               ) THEN
                RAISE EXCEPTION 'ingestion job workspace snapshot is immutable';
            END IF;

            IF new_top_workspace_id IS NOT NULL
               OR new_worker_workspace_id IS NOT NULL THEN
                SELECT workspace_id::text INTO source_workspace_id
                FROM public.data_sources
                WHERE id = NEW.data_source_id;
                IF (
                    new_top_workspace_id IS NOT NULL
                    AND source_workspace_id
                        IS DISTINCT FROM new_top_workspace_id
                ) OR (
                    new_worker_workspace_id IS NOT NULL
                    AND source_workspace_id
                        IS DISTINCT FROM new_worker_workspace_id
                ) THEN
                    RAISE EXCEPTION
                        'ingestion job workspace snapshot does not match source';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER {TRIGGER_NAME}
        BEFORE INSERT OR UPDATE ON ingestion_jobs
        FOR EACH ROW
        EXECUTE FUNCTION {FUNCTION_NAME}();
        """
    )


def downgrade() -> None:
    """Restore repaired rows and the original update-only trigger."""
    op.execute(
        f"""
        DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON ingestion_jobs;

        UPDATE ingestion_jobs AS job
        SET step_details = CASE
            WHEN repair.previous_step_details IS NULL
             AND (
                COALESCE(job.step_details, '{{}}'::jsonb) - 'workspace_id'
             ) = '{{}}'::jsonb
            THEN NULL
            ELSE COALESCE(job.step_details, '{{}}'::jsonb) - 'workspace_id'
        END
        FROM {REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id;

        DROP TABLE {REPAIR_TABLE};

        CREATE OR REPLACE FUNCTION {FUNCTION_NAME}()
        RETURNS trigger AS $$
        BEGIN
            IF OLD.step_details #>> '{{worker,workspace_id}}'
                IS DISTINCT FROM NEW.step_details #>> '{{worker,workspace_id}}'
            OR OLD.step_details ->> 'workspace_id'
                IS DISTINCT FROM NEW.step_details ->> 'workspace_id'
            THEN
                RAISE EXCEPTION 'ingestion job workspace snapshot is immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER {TRIGGER_NAME}
        BEFORE UPDATE OF step_details ON ingestion_jobs
        FOR EACH ROW
        EXECUTE FUNCTION {FUNCTION_NAME}();
        """
    )
