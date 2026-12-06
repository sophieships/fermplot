"""Store immutable equivalence targets in analysis plan revisions.

Alpha needs no corpus reload. Downgrade refuses to discard authored targets.
"""

import sqlalchemy as sa

from alembic import op

revision = "equivalence_targets_20261206"
down_revision = "titer_bases_20261206"
branch_labels = None
depends_on = None

_TABLE = "experiment_analysis_plan_equivalence_targets"
_RESPONSES = "experiment_response_definitions"
_SCOPE = "uq_response_definition_scope_scale"


def upgrade() -> None:
    """Create scoped target storage and seal it with each plan revision."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET CONSTRAINTS trg_experiment_response_definitions_primary IMMEDIATE")
    op.create_unique_constraint(_SCOPE, _RESPONSES, ["id", "experiment_id", "workspace_id", "analysis_scale"])
    op.execute("SET CONSTRAINTS trg_experiment_response_definitions_primary DEFERRED")
    op.create_table(
        _TABLE,
        sa.Column("plan_revision_id", sa.Uuid(), primary_key=True),
        sa.Column("response_id", sa.Uuid(), primary_key=True),
        sa.Column("factor_id", sa.Uuid(), primary_key=True),
        sa.Column("level", sa.Text(), primary_key=True),
        sa.Column("reference_level", sa.Text(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_scale", sa.Text(), nullable=False),
        sa.Column("low", sa.Double()),
        sa.Column("high", sa.Double()),
        sa.Column("ratio_low", sa.Double()),
        sa.Column("ratio_high", sa.Double()),
        sa.Column("after_results", sa.Boolean(), nullable=False),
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
            name="fk_analysis_plan_target_revision",
        ),
        sa.ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id", "analysis_scale"],
            [f"{_RESPONSES}.{column}" for column in ("id", "experiment_id", "workspace_id", "analysis_scale")],
            name="fk_analysis_plan_target_response",
        ),
        sa.ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            ["factor_definitions.id", "factor_definitions.experiment_id", "factor_definitions.workspace_id"],
            name="fk_analysis_plan_target_factor",
        ),
        sa.CheckConstraint("level <> reference_level", name="chk_analysis_plan_target_levels"),
        sa.CheckConstraint(
            "(analysis_scale = 'raw' AND low IS NOT NULL AND high IS NOT NULL "
            "AND low > '-Infinity' AND low < 0 AND high > 0 AND high < 'Infinity' "
            "AND ratio_low IS NULL AND ratio_high IS NULL) OR "
            "(analysis_scale = 'log' AND ratio_low IS NOT NULL AND ratio_high IS NOT NULL "
            "AND ratio_low > 0 AND ratio_low < 1 AND ratio_high > 1 AND ratio_high < 'Infinity' "
            "AND low IS NULL AND high IS NULL)",
            name="chk_analysis_plan_target_margin",
        ),
    )
    op.execute(f"""
        CREATE TRIGGER trg_analysis_plan_target_sealed
        BEFORE INSERT ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_late_plan_coding();
        CREATE TRIGGER trg_analysis_plan_target_immutable
        BEFORE UPDATE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_analysis_plan_target_retained
        BEFORE DELETE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade() -> None:
    """Remove target storage before any equivalence targets are authored."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {_TABLE} LIMIT 1")):
        raise RuntimeError("Authored analysis plan equivalence targets require a backup to downgrade")
    op.drop_table(_TABLE)
    op.drop_constraint(_SCOPE, _RESPONSES, type_="unique")
