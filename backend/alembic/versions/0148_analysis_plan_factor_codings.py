"""Store factor codings in immutable analysis plan revisions.

Alpha needs no corpus reload. Downgrade refuses to discard authored codings.
"""

import sqlalchemy as sa

from alembic import op

revision = "plan_factor_codings_20261206"
down_revision = "run_gas_sources_20261206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the revision-scoped coding table and protect its history."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Replaying from before the plan backfill can leave deferred events on the revisions.
    op.execute("SET CONSTRAINTS fk_analysis_plan_change IMMEDIATE")
    op.create_unique_constraint(
        "uq_analysis_plan_revision_scope",
        "experiment_analysis_plan_revisions",
        ["id", "experiment_id", "workspace_id"],
    )
    op.execute("SET CONSTRAINTS fk_analysis_plan_change DEFERRED")
    op.create_table(
        "experiment_analysis_plan_factor_codings",
        sa.Column("plan_revision_id", sa.Uuid(), primary_key=True),
        sa.Column("factor_id", sa.Uuid(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("coding", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "experiment_id", "workspace_id"],
            [
                "experiment_analysis_plan_revisions.id",
                "experiment_analysis_plan_revisions.experiment_id",
                "experiment_analysis_plan_revisions.workspace_id",
            ],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_coding_revision",
        ),
        sa.ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            ["factor_definitions.id", "factor_definitions.experiment_id", "factor_definitions.workspace_id"],
            name="fk_analysis_plan_coding_factor",
        ),
        sa.CheckConstraint("coding IN ('number', 'categories')", name="chk_analysis_plan_factor_coding"),
    )
    op.execute("""
        CREATE FUNCTION public.fermplot_refuse_late_plan_coding() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.experiment_analysis_plan_revisions
                       WHERE id = NEW.plan_revision_id) THEN
                RAISE EXCEPTION 'analysis plan revision already sealed' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_analysis_plan_coding_sealed
        BEFORE INSERT ON experiment_analysis_plan_factor_codings
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_late_plan_coding();
        CREATE TRIGGER trg_analysis_plan_coding_immutable
        BEFORE UPDATE ON experiment_analysis_plan_factor_codings
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_analysis_plan_coding_retained
        BEFORE DELETE ON experiment_analysis_plan_factor_codings
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade() -> None:
    """Remove coding storage only before any codings are authored."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE experiment_analysis_plan_factor_codings IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM experiment_analysis_plan_factor_codings LIMIT 1")):
        raise RuntimeError("Authored analysis plan factor codings require a backup to downgrade")
    op.drop_table("experiment_analysis_plan_factor_codings")
    op.execute("DROP FUNCTION public.fermplot_refuse_late_plan_coding()")
    op.drop_constraint("uq_analysis_plan_revision_scope", "experiment_analysis_plan_revisions", type_="unique")
