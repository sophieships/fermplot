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


def downgrade() -> None:
    """Remove ingestion workspace snapshot immutability."""
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON ingestion_jobs")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION_NAME}()")
