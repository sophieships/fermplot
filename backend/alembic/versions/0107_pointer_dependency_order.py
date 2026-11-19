"""Order a response cell's current pointer by admission only between equal dependencies.

``fermplot_order_response_results`` refused every move of a cell's current pointer to a
job admitted earlier. A job admitted under pilot plan A, published after the plan was
switched to B and back to A, could then not replace the B result, and the cell stayed
stale. The pointer may now move to an earlier admission when that job's dependency
digest differs from the current pointer's job's, the job is running (as it is while it
publishes) or succeeded, and the pointer names the active plan. Between jobs with the
same dependency digest the later admission still wins. The pointer's spec version, run
revision, catalogue epoch and publication time still never move back.

No row changes and alpha needs no corpus reload. Downgrade restores the rule that orders
every move by admission.

Revision ID: pointer_order_20261119_01
Revises: cleanup_failures_20261119_01
Create Date: 2026-11-19
"""

from alembic import op

revision = "pointer_order_20261119_01"
down_revision = "cleanup_failures_20261119_01"
branch_labels = None
depends_on = None

_ORDER = """
CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE previous_job record; next_job record;
BEGIN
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
    RETURN NEW;
END $$;
"""

_ADMISSION_ONLY = """
CREATE OR REPLACE FUNCTION public.fermplot_order_response_results() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE previous_order bigint; next_order bigint;
BEGIN
    SELECT enqueue_order INTO previous_order FROM public.jobs WHERE id = OLD.job_id;
    SELECT enqueue_order INTO next_order FROM public.jobs WHERE id = NEW.job_id;
    IF next_order < previous_order THEN
        RAISE EXCEPTION 'response result pointer cannot move to an older admission'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    """Let a running or succeeded earlier admission under the active plan replace other dependencies."""
    op.execute(_ORDER)


def downgrade() -> None:
    """Compare admission order on every pointer move again."""
    op.execute(_ADMISSION_ONLY)
