"""Refuse, at commit, a reversed curation action that names no reverser.

A remap reversal marks its action ``reversed`` before the reprocess and records the
reverser only once the reversal row exists after it, so the pair is judged by a
deferred constraint trigger rather than a CHECK. A transaction that deletes a reversal
row alone now fails at commit, because the ``SET NULL`` it triggers leaves the reversed
action without a reverser.

Revision ID: reverser_pair_20261107_01
Revises: experiment_guard_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "reverser_pair_20261107_01"
down_revision = "experiment_guard_20261107_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the pair guard and bind it, deferred, to inserts and reversal updates."""
    op.execute(
        """
        CREATE FUNCTION public.fermplot_guard_curation_reverser_pair() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM public.curation_actions
                WHERE id = NEW.id AND status = 'reversed' AND reversed_by_action_id IS NULL
            ) THEN
                RAISE EXCEPTION 'curation action % is reversed but names no reverser', NEW.id
                    USING ERRCODE = '23514',
                    CONSTRAINT = 'trg_curation_actions_reverser_pair';
            END IF;
            RETURN NULL;
        END
        $$;

        CREATE CONSTRAINT TRIGGER trg_curation_actions_reverser_pair
        AFTER INSERT OR UPDATE OF status, reversed_by_action_id ON curation_actions
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW
        WHEN (NEW.status = 'reversed' AND NEW.reversed_by_action_id IS NULL)
        EXECUTE FUNCTION public.fermplot_guard_curation_reverser_pair();
        """
    )


def downgrade() -> None:
    """Drop the trigger and its function."""
    op.execute("DROP TRIGGER trg_curation_actions_reverser_pair ON curation_actions")
    op.execute("DROP FUNCTION public.fermplot_guard_curation_reverser_pair()")
