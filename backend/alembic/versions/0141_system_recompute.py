"""Track automatic response recompute generations and wake the worker on catalogue changes.

Alpha needs no corpus reload.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "system_recompute_20261206_01"
down_revision = "response_values_20261206_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Seed the first sweep and publish commit-time notifications for generation changes."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "system_recompute_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("swept_generation", JSONB(none_as_null=True)),
        sa.Column("sweeping_generation", JSONB(none_as_null=True)),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("blocked_reason", sa.Text()),
        sa.Column("progress", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("settled_at", sa.TIMESTAMP(timezone=True)),
        sa.CheckConstraint("id = 1", name="chk_system_recompute_singleton"),
        sa.CheckConstraint(
            "status IN ('settled', 'sweeping', 'blocked')", name="chk_system_recompute_status"
        ),
        sa.CheckConstraint(
            "(status = 'blocked') = (blocked_reason IS NOT NULL)",
            name="chk_system_recompute_blocked_reason",
        ),
    )
    op.execute("INSERT INTO system_recompute_state (id, status) VALUES (1, 'sweeping')")
    op.execute("""
        CREATE FUNCTION public.fermplot_wake_system_recompute() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('fermplot_job_wake', 'system_recompute');
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER trg_epoch_wake_system_recompute
        AFTER UPDATE ON public.scientific_catalog_epoch FOR EACH ROW
        WHEN (OLD.revision IS DISTINCT FROM NEW.revision)
        EXECUTE FUNCTION public.fermplot_wake_system_recompute();
        CREATE TRIGGER trg_plan_wake_system_recompute
        AFTER UPDATE ON public.active_pilot_catalogue_plan FOR EACH ROW
        WHEN (OLD.registration_id IS DISTINCT FROM NEW.registration_id)
        EXECUTE FUNCTION public.fermplot_wake_system_recompute();
    """)


def downgrade() -> None:
    """Drop the wake triggers and the rebuildable sweep state."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER trg_epoch_wake_system_recompute ON public.scientific_catalog_epoch")
    op.execute("DROP TRIGGER trg_plan_wake_system_recompute ON public.active_pilot_catalogue_plan")
    op.execute("DROP FUNCTION public.fermplot_wake_system_recompute()")
    op.drop_table("system_recompute_state")
