"""Store immutable response limits in analysis plan revisions.

Alpha needs no corpus reload. Downgrade refuses to discard authored limits.
"""

import sqlalchemy as sa

from alembic import op

revision = "plan_response_limits_20261207"
down_revision = "balance_manifests_20261207"
branch_labels = None
depends_on = None

_TABLE = "experiment_analysis_plan_response_limits"


def upgrade() -> None:
    """Create scoped limit storage that is sealed when the plan revision is written."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        _TABLE,
        sa.Column("plan_revision_id", sa.Uuid(), primary_key=True),
        sa.Column("response_id", sa.Uuid(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_scale", sa.Text(), nullable=False),
        sa.Column("lower", sa.Double()),
        sa.Column("upper", sa.Double()),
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
            name="fk_analysis_plan_limit_revision",
        ),
        sa.ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id", "analysis_scale"],
            [
                "experiment_response_definitions.id",
                "experiment_response_definitions.experiment_id",
                "experiment_response_definitions.workspace_id",
                "experiment_response_definitions.analysis_scale",
            ],
            name="fk_analysis_plan_limit_response",
        ),
        sa.CheckConstraint(
            "(lower IS NOT NULL OR upper IS NOT NULL) AND "
            "(lower > '-Infinity' AND lower < 'Infinity') AND "
            "(upper > '-Infinity' AND upper < 'Infinity') AND lower < upper AND "
            "(analysis_scale <> 'log' OR (lower > 0 AND upper > 0))",
            name="chk_analysis_plan_limit_bounds",
        ),
    )
    op.execute(f"""
        CREATE TRIGGER trg_analysis_plan_limit_sealed
        BEFORE INSERT ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_late_plan_coding();
        CREATE TRIGGER trg_analysis_plan_limit_immutable
        BEFORE UPDATE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_analysis_plan_limit_retained
        BEFORE DELETE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade() -> None:
    """Remove limit storage before any response limits are authored."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {_TABLE} LIMIT 1")):
        raise RuntimeError("Authored analysis plan response limits require a backup to downgrade")
    op.drop_table(_TABLE)
