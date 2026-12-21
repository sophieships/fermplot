"""Retain planned controls with immutable analysis plan revisions.

Alpha does not need a corpus reload. Earlier revisions have unknown controls.

Revision ID: analysis_plan_controls_20261221
Revises: workspace_citation_20261209
"""

import sqlalchemy as sa
from alembic import op

revision = "analysis_plan_controls_20261221"
down_revision = "workspace_citation_20261209"
branch_labels = None
depends_on = None

_PLANS = "experiment_analysis_plan_revisions"
_FACTORS = "experiment_analysis_plan_factor_codings"
_CHECK = "chk_analysis_plan_factor_stratum"


def upgrade() -> None:
    op.add_column(_PLANS, sa.Column("has_control", sa.Boolean()))
    op.add_column(_FACTORS, sa.Column("control_name", sa.Text()))
    op.add_column(_FACTORS, sa.Column("control_value", sa.Text()))
    op.drop_constraint(_CHECK, _FACTORS, type_="check")
    op.create_check_constraint(
        _CHECK,
        _FACTORS,
        "(coding IS NOT NULL OR stratum IS NOT NULL OR control_name IS NOT NULL) "
        "AND (control_name IS NOT NULL OR control_value IS NULL) "
        "AND stratum IN ('whole_plot', 'sub_plot')",
    )


def downgrade() -> None:
    op.execute("LOCK TABLE experiment_analysis_plan_revisions, experiment_analysis_plan_factor_codings")
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM experiment_analysis_plan_revisions WHERE has_control IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("The previous schema cannot retain analysis plan controls.")
    op.drop_constraint(_CHECK, _FACTORS, type_="check")
    op.create_check_constraint(
        _CHECK,
        _FACTORS,
        "(coding IS NOT NULL OR stratum IS NOT NULL) AND stratum IN ('whole_plot', 'sub_plot')",
    )
    op.drop_column(_FACTORS, "control_value")
    op.drop_column(_FACTORS, "control_name")
    op.drop_column(_PLANS, "has_control")
