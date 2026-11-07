"""Refuse a run status move that ADR-0006 does not list.

The trigger fires only when the status changes, so every existing row stays valid and an
update that leaves the status alone is never judged. ``chk_runs_status`` keeps the
vocabulary.

Revision ID: run_status_guard_20261106_01
Revises: revoke_suspended_20261106_01
Create Date: 2026-11-06
"""

from alembic import op

revision = "run_status_guard_20261106_01"
down_revision = "revoke_suspended_20261106_01"
branch_labels = None
depends_on = None

_ALLOWED = (
    ("draft", "completed"),
    ("completed", "draft"),
    ("draft", "archived"),
    ("running", "archived"),
    ("completed", "archived"),
    ("archived", "draft"),
    ("archived", "completed"),
)


def upgrade() -> None:
    """Create the guard function and bind it to status changes on ``runs``."""
    pairs = ",\n                ".join(f"('{source}', '{target}')" for source, target in _ALLOWED)
    op.execute(
        f"""
        CREATE FUNCTION public.fermplot_guard_run_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (OLD.status, NEW.status) NOT IN (
                {pairs}
            ) THEN
                RAISE EXCEPTION 'run % cannot move from % to %', OLD.id, OLD.status,
                    NEW.status USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$;

        CREATE TRIGGER runs_guard_status
        BEFORE UPDATE OF status ON runs
        FOR EACH ROW
        WHEN (OLD.status IS DISTINCT FROM NEW.status)
        EXECUTE FUNCTION fermplot_guard_run_status();
        """
    )


def downgrade() -> None:
    """Drop the trigger and its function."""
    op.execute("DROP TRIGGER runs_guard_status ON runs")
    op.execute("DROP FUNCTION public.fermplot_guard_run_status()")
