"""Refuse a study status move that the study lifecycle does not list.

The trigger fires only when the status changes, so every existing row stays valid and an
update that leaves the status alone is never judged. ``chk_experiments_status`` keeps the
vocabulary.

Revision ID: experiment_guard_20261107_01
Revises: analysis_status_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "experiment_guard_20261107_01"
down_revision = "analysis_status_20261107_01"
branch_labels = None
depends_on = None

_ALLOWED = (
    ("planned", "active"),
    ("active", "completed"),
    ("completed", "active"),
    ("planned", "archived"),
    ("active", "archived"),
    ("completed", "archived"),
    ("archived", "planned"),
    ("archived", "active"),
    ("archived", "completed"),
    ("legacy", "planned"),
    ("legacy", "active"),
    ("legacy", "completed"),
    ("legacy", "archived"),
)


def upgrade() -> None:
    """Create the guard function and bind it to status changes on ``experiments``."""
    pairs = ",\n                ".join(f"('{source}', '{target}')" for source, target in _ALLOWED)
    op.execute(
        f"""
        CREATE FUNCTION public.fermplot_guard_experiment_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (OLD.status, NEW.status) NOT IN (
                {pairs}
            ) THEN
                RAISE EXCEPTION 'experiment % cannot move from % to %', OLD.id, OLD.status,
                    NEW.status USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$;

        CREATE TRIGGER experiments_guard_status
        BEFORE UPDATE OF status ON experiments
        FOR EACH ROW
        WHEN (OLD.status IS DISTINCT FROM NEW.status)
        EXECUTE FUNCTION fermplot_guard_experiment_status();
        """
    )


def downgrade() -> None:
    """Drop the trigger and its function."""
    op.execute("DROP TRIGGER experiments_guard_status ON experiments")
    op.execute("DROP FUNCTION public.fermplot_guard_experiment_status()")
