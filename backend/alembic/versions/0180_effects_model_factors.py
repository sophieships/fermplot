"""Pin selected model factors and one interaction to analysis plan revisions.

Alpha does not need a corpus reload. Existing plans keep whole model families.

Revision ID: effects_model_factors_20261218
Revises: analysis_plan_controls_20261221
"""

import sqlalchemy as sa
from alembic import op

revision = "effects_model_factors_20261218"
down_revision = "analysis_plan_controls_20261221"
branch_labels = None
depends_on = None

_FACTORS = "experiment_analysis_plan_factor_codings"
_PAIRS = "experiment_analysis_plan_interactions"
_CHECK = "chk_analysis_plan_factor_stratum"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        _FACTORS, sa.Column("model_factor", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_table(
        _PAIRS,
        sa.Column("plan_revision_id", sa.Uuid(), primary_key=True),
        sa.Column("first_factor_id", sa.Uuid(), nullable=False),
        sa.Column("second_factor_id", sa.Uuid(), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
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
            name="fk_analysis_plan_interaction_revision",
        ),
        *(
            sa.ForeignKeyConstraint(
                [f"{side}_factor_id", "experiment_id", "workspace_id"],
                [
                    "factor_definitions.id",
                    "factor_definitions.experiment_id",
                    "factor_definitions.workspace_id",
                ],
                name=f"fk_analysis_plan_interaction_{side}",
            )
            for side in ("first", "second")
        ),
        sa.CheckConstraint(
            "first_factor_id < second_factor_id", name="chk_analysis_plan_interaction"
        ),
    )
    op.execute(f"""
        CREATE TRIGGER trg_analysis_plan_interaction_sealed
        BEFORE INSERT ON {_PAIRS}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_late_plan_coding();
        CREATE TRIGGER trg_analysis_plan_interaction_immutable
        BEFORE UPDATE ON {_PAIRS}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_analysis_plan_interaction_retained
        BEFORE DELETE ON {_PAIRS}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)
    op.drop_constraint(_CHECK, _FACTORS, type_="check")
    op.create_check_constraint(
        _CHECK,
        _FACTORS,
        "(coding IS NOT NULL OR stratum IS NOT NULL OR control_name IS NOT NULL OR model_factor) "
        "AND (control_name IS NOT NULL OR control_value IS NULL) "
        "AND stratum IN ('whole_plot', 'sub_plot')",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_FACTORS}, {_PAIRS} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(f"SELECT EXISTS (SELECT FROM {_FACTORS} WHERE model_factor) "
                f"OR EXISTS (SELECT FROM {_PAIRS})")
    ):
        raise RuntimeError("Selected model terms cannot be represented by the previous schema.")
    op.drop_table(_PAIRS)
    op.drop_constraint(_CHECK, _FACTORS, type_="check")
    op.create_check_constraint(
        _CHECK,
        _FACTORS,
        "(coding IS NOT NULL OR stratum IS NOT NULL OR control_name IS NOT NULL) "
        "AND (control_name IS NOT NULL OR control_value IS NULL) "
        "AND stratum IN ('whole_plot', 'sub_plot')",
    )
    op.drop_column(_FACTORS, "model_factor")
