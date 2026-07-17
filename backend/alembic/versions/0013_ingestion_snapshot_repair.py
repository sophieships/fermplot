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

        DO $validate_step_details$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM public.ingestion_jobs
                WHERE step_details IS NOT NULL
                  AND jsonb_typeof(step_details) <> 'object'
            ) THEN
                RAISE EXCEPTION
                    'ingestion job step_details must be a JSON object';
            END IF;
        END;
        $validate_step_details$;

        CREATE TABLE public.{REPAIR_TABLE} (
            job_id uuid PRIMARY KEY
                REFERENCES public.ingestion_jobs(id) ON DELETE CASCADE,
            previous_step_details jsonb
        );

        INSERT INTO public.{REPAIR_TABLE} (job_id, previous_step_details)
        SELECT job.id, job.step_details
        FROM public.ingestion_jobs AS job
        JOIN public.data_sources AS source ON source.id = job.data_source_id
        WHERE source.workspace_id IS NOT NULL
          AND (
              job.step_details ->> 'workspace_id'
                  IS DISTINCT FROM source.workspace_id::text
              OR (
                  job.step_details #> '{{worker,workspace_id}}' IS NOT NULL
                  AND job.step_details #>> '{{worker,workspace_id}}'
                      IS DISTINCT FROM source.workspace_id::text
              )
          );

        UPDATE public.ingestion_jobs AS job
        SET step_details = jsonb_set(
            CASE
                WHEN job.step_details #> '{{worker,workspace_id}}' IS NOT NULL
                THEN jsonb_set(
                    COALESCE(job.step_details, '{{}}'::jsonb),
                    '{{worker,workspace_id}}',
                    to_jsonb(source.workspace_id::text),
                    true
                )
                ELSE COALESCE(job.step_details, '{{}}'::jsonb)
            END,
            '{{workspace_id}}',
            to_jsonb(source.workspace_id::text),
            true
        )
        FROM public.data_sources AS source, public.{REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id
          AND source.id = job.data_source_id;

        CREATE OR REPLACE FUNCTION {FUNCTION_NAME}()
        RETURNS trigger AS $$
        DECLARE
            new_top_workspace_id text;
            new_worker_workspace_id text;
            new_top_workspace_present boolean;
            new_worker_workspace_present boolean;
            source_workspace_id text;
        BEGIN
            IF NEW.step_details IS NOT NULL
               AND jsonb_typeof(NEW.step_details) <> 'object' THEN
                RAISE EXCEPTION
                    'ingestion job step_details must be a JSON object';
            END IF;

            SELECT workspace_id::text INTO source_workspace_id
            FROM public.data_sources
            WHERE id = NEW.data_source_id;

            IF source_workspace_id IS NULL THEN
                RAISE EXCEPTION
                    'ingestion job workspace snapshot does not match source';
            END IF;

            new_top_workspace_id := NEW.step_details ->> 'workspace_id';
            new_worker_workspace_id :=
                NEW.step_details #>> '{{worker,workspace_id}}';
            new_top_workspace_present :=
                COALESCE(NEW.step_details ? 'workspace_id', false);
            new_worker_workspace_present :=
                NEW.step_details #> '{{worker,workspace_id}}' IS NOT NULL;

            IF TG_OP = 'INSERT'
               AND NOT new_top_workspace_present
               AND NOT new_worker_workspace_present THEN
                NEW.step_details := jsonb_set(
                    COALESCE(NEW.step_details, '{{}}'::jsonb),
                    '{{workspace_id}}',
                    to_jsonb(source_workspace_id),
                    true
                );
                new_top_workspace_id := source_workspace_id;
                new_top_workspace_present := true;
            END IF;

            IF TG_OP = 'UPDATE'
               AND (
                   OLD.step_details -> 'workspace_id'
                       IS DISTINCT FROM NEW.step_details -> 'workspace_id'
                   OR OLD.step_details #> '{{worker,workspace_id}}'
                       IS DISTINCT FROM
                           NEW.step_details #> '{{worker,workspace_id}}'
               ) THEN
                RAISE EXCEPTION 'ingestion job workspace snapshot is immutable';
            END IF;

            IF (
                new_top_workspace_present
                AND source_workspace_id IS DISTINCT FROM new_top_workspace_id
            ) OR (
                new_worker_workspace_present
                AND source_workspace_id IS DISTINCT FROM new_worker_workspace_id
            ) THEN
                RAISE EXCEPTION
                    'ingestion job workspace snapshot does not match source';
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

        UPDATE public.ingestion_jobs AS job
        SET step_details = CASE
            WHEN repair.previous_step_details ? 'workspace_id'
            THEN jsonb_set(
                COALESCE(job.step_details, '{{}}'::jsonb),
                '{{workspace_id}}',
                repair.previous_step_details -> 'workspace_id',
                true
            )
            ELSE COALESCE(job.step_details, '{{}}'::jsonb) - 'workspace_id'
        END
        FROM public.{REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id;

        UPDATE public.ingestion_jobs AS job
        SET step_details = jsonb_set(
            COALESCE(job.step_details, '{{}}'::jsonb),
            '{{worker,workspace_id}}',
            repair.previous_step_details #> '{{worker,workspace_id}}',
            true
        )
        FROM public.{REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id
          AND repair.previous_step_details
              #> '{{worker,workspace_id}}' IS NOT NULL;

        UPDATE public.ingestion_jobs AS job
        SET step_details = NULL
        FROM public.{REPAIR_TABLE} AS repair
        WHERE repair.job_id = job.id
          AND repair.previous_step_details IS NULL
          AND job.step_details = '{{}}'::jsonb;

        DROP TABLE public.{REPAIR_TABLE};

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
