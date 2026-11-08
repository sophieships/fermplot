"""Refuse, at commit, a running screening batch with no open attempt for its admission.

A claim moves the batch to ``running`` before its attempt row is inserted, and a release
moves the batch in the same transaction, so the pair is judged by deferred constraint
triggers. A batch that enters ``running``, or whose open attempt is released, deleted or
re-pointed, must hold an unreleased attempt for its current ``receipt_id`` at commit.
The revision only adds triggers, so every stored row stays valid; a row that already
breaks the rule can still leave ``running``.

Revision ID: screening_running_20261108_01
Revises: archived_ws_member_20261108_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "screening_running_20261108_01"
down_revision = "archived_ws_member_20261108_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the guard and bind it, deferred, to batch and attempt writes."""
    op.execute(
        """
        CREATE FUNCTION public.fermplot_guard_screening_running_attempt() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            target uuid;
        BEGIN
            IF TG_TABLE_NAME = 'screening_import_batches' THEN
                target := NEW.id;
            ELSE
                target := OLD.batch_id;
            END IF;
            IF EXISTS (
                SELECT 1 FROM public.screening_import_batches AS b
                WHERE b.id = target AND b.state = 'running'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.screening_import_attempts AS a
                      WHERE a.batch_id = b.id AND a.receipt_id = b.receipt_id
                        AND a.released_at IS NULL
                  )
            ) THEN
                RAISE EXCEPTION 'running screening import batch % has no open attempt', target
                    USING ERRCODE = '23514',
                    CONSTRAINT = 'trg_screening_running_attempt';
            END IF;
            RETURN NULL;
        END
        $$;

        CREATE CONSTRAINT TRIGGER trg_screening_batches_running_attempt
        AFTER INSERT OR UPDATE OF state, receipt_id ON screening_import_batches
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW WHEN (NEW.state = 'running')
        EXECUTE FUNCTION public.fermplot_guard_screening_running_attempt();

        CREATE CONSTRAINT TRIGGER trg_screening_attempts_running_attempt
        AFTER UPDATE OF released_at, receipt_id, batch_id OR DELETE ON screening_import_attempts
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW WHEN (OLD.released_at IS NULL)
        EXECUTE FUNCTION public.fermplot_guard_screening_running_attempt();
        """
    )


def downgrade() -> None:
    """Drop the triggers and their function; stored rows are untouched."""
    op.execute(
        "DROP TRIGGER trg_screening_attempts_running_attempt ON screening_import_attempts"
    )
    op.execute("DROP TRIGGER trg_screening_batches_running_attempt ON screening_import_batches")
    op.execute("DROP FUNCTION public.fermplot_guard_screening_running_attempt()")
