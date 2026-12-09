"""Store whole-plot labels and analysis plan factor strata.

Alpha does not need a corpus reload. Downgrade requires no split-plot declarations.

Revision ID: split_plot_design_20261209
Revises: metric_titer_defaults_20261209
"""

import sqlalchemy as sa
from alembic import op

revision = "split_plot_design_20261209"
down_revision = "metric_titer_defaults_20261209"
branch_labels = None
depends_on = None

_FACTORS = "experiment_analysis_plan_factor_codings"
_UNITS = "experiment_design_units"


def upgrade() -> None:
    """Add whole-plot labels and allow plans to declare coding, stratum, or both."""
    op.add_column(_UNITS, sa.Column("whole_plot_label", sa.String(120)))
    op.add_column(_FACTORS, sa.Column("stratum", sa.Text()))
    op.alter_column(_FACTORS, "coding", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint(
        "chk_analysis_plan_factor_stratum",
        _FACTORS,
        "(coding IS NOT NULL OR stratum IS NOT NULL) AND stratum IN ('whole_plot', 'sub_plot')",
    )


def downgrade() -> None:
    """Restore the previous schema when no split-plot declarations would be lost."""
    op.execute("LOCK TABLE experiment_design_units, experiment_analysis_plan_factor_codings")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM experiment_analysis_plan_factor_codings "
            "WHERE stratum IS NOT NULL) OR EXISTS (SELECT 1 FROM experiment_design_units "
            "WHERE whole_plot_label IS NOT NULL)"
        )
    ):
        raise RuntimeError("Split-plot declarations cannot be represented by the previous schema.")
    op.drop_constraint("chk_analysis_plan_factor_stratum", _FACTORS, type_="check")
    op.alter_column(_FACTORS, "coding", existing_type=sa.Text(), nullable=False)
    op.drop_column(_FACTORS, "stratum")
    op.drop_column(_UNITS, "whole_plot_label")
