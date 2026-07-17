"""Make ingestion job workspace snapshots immutable.

Revision ID: 0008_job_workspace_snapshot
Revises: 0007_unresolved_metric_mappings
"""

from alembic import op

revision = "0008_job_workspace_snapshot"
down_revision = "0007_unresolved_metric_mappings"
branch_labels = None
depends_on = None

FUNCTION_NAME = "fermplot_check_ingestion_workspace_snapshot"
TRIGGER_NAME = "trg_ingestion_jobs_workspace_snapshot"


def upgrade() -> None:
    """Reject changes to queued and direct pipeline workspace snapshots."""
    op.execute(
        f"""
        UPDATE ingestion_jobs AS job
        SET step_details = jsonb_set(
            COALESCE(job.step_details, '{{}}'::jsonb),
            '{{workspace_id}}',
            to_jsonb(source.workspace_id::text),
            true
        )
        FROM data_sources AS source
        WHERE source.id = job.data_source_id
          AND source.workspace_id IS NOT NULL
          AND job.step_details ->> 'workspace_id' IS NULL
          AND job.step_details #>> '{{worker,workspace_id}}' IS NULL;

        CREATE OR REPLACE FUNCTION {FUNCTION_NAME}()
        RETURNS trigger AS $$
        DECLARE
            old_workspace_id text;
            new_workspace_id text;
            source_workspace_id text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                old_workspace_id := COALESCE(
                    OLD.step_details ->> 'workspace_id',
                    OLD.step_details #>> '{{worker,workspace_id}}'
                );
            END IF;
            new_workspace_id := COALESCE(
                NEW.step_details ->> 'workspace_id',
                NEW.step_details #>> '{{worker,workspace_id}}'
            );

            IF old_workspace_id IS NOT NULL
               AND old_workspace_id IS DISTINCT FROM new_workspace_id THEN
                RAISE EXCEPTION 'ingestion job workspace snapshot is immutable';
            END IF;
            IF new_workspace_id IS NOT NULL THEN
                SELECT workspace_id::text
                INTO source_workspace_id
                FROM data_sources
                WHERE id = NEW.data_source_id;
                IF source_workspace_id IS DISTINCT FROM new_workspace_id THEN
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
    """Remove ingestion workspace snapshot immutability."""
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON ingestion_jobs")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION_NAME}()")
