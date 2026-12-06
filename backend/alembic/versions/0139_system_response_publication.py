"""Reserve completed experiment response publication for the system credential.

Alpha needs no corpus reload. Upgrade and downgrade preserve existing pointers
and completion evidence.
"""

from alembic import op

revision = "system_publication_20261206_01"
down_revision = "event_kinds_20261206_01"
branch_labels = None
depends_on = None

_ORDER = """
    SELECT job.enqueue_order, subject.dependency_digest INTO previous_job
      FROM public.jobs AS job JOIN public.response_jobs AS subject ON subject.id = job.id
     WHERE job.id = OLD.job_id;
    SELECT job.enqueue_order, job.state, subject.dependency_digest INTO next_job
      FROM public.jobs AS job JOIN public.response_jobs AS subject ON subject.id = job.id
     WHERE job.id = NEW.job_id;
    IF next_job.enqueue_order < previous_job.enqueue_order THEN
        IF next_job.dependency_digest IS NOT DISTINCT FROM previous_job.dependency_digest THEN
            RAISE EXCEPTION 'response result pointer cannot move to an older admission'
                USING ERRCODE = '23514';
        END IF;
        IF next_job.state NOT IN ('running', 'succeeded') THEN
            RAISE EXCEPTION 'response result pointer cannot move to an older % job',
                next_job.state USING ERRCODE = '23514';
        END IF;
        IF NEW.plan_registration_id IS DISTINCT FROM (
            SELECT registration_id FROM public.active_pilot_catalogue_plan WHERE id = 1
        ) THEN
            RAISE EXCEPTION 'response result pointer cannot move to an inactive plan'
                USING ERRCODE = '23514';
        END IF;
    END IF;
"""


def upgrade() -> None:
    """Fence pointer inserts and moves by experiment status and job credential."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE previous_job record; next_job record; experiment_status text;
        BEGIN
            SELECT status INTO experiment_status FROM public.experiments
             WHERE id = NEW.experiment_id AND workspace_id = NEW.workspace_id FOR SHARE;
            IF experiment_status NOT IN ('planned', 'active') AND (
                experiment_status <> 'completed' OR NOT EXISTS (
                    SELECT 1 FROM public.jobs WHERE id = NEW.job_id AND credential_kind = 'system'
                )
            ) THEN
                RAISE EXCEPTION 'response result pointer requires an editable experiment or a system job in a completed experiment'
                    USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'UPDATE' THEN
                {_ORDER}
            END IF;
            RETURN NEW;
        END $$;
        CREATE OR REPLACE TRIGGER trg_response_results_admission
        BEFORE INSERT OR UPDATE ON public.experiment_response_results
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_order_response_results();
    """)


def downgrade() -> None:
    """Restore the pointer trigger that checks admission order on updates."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE previous_job record; next_job record;
        BEGIN
            {_ORDER}
            RETURN NEW;
        END $$;
        CREATE OR REPLACE TRIGGER trg_response_results_admission
        BEFORE UPDATE ON public.experiment_response_results
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_order_response_results();
    """)
