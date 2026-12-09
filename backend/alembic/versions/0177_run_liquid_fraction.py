"""Store the liquid fraction of a run's working volume.

Alpha needs no corpus reload.
"""

import sqlalchemy as sa

from alembic import op

revision = "run_liquid_fraction_20261209"
down_revision = "split_plot_design_20261209"
branch_labels = None
depends_on = None

_TABLE = "run_volume_sources"
_CHECK = "chk_run_volume_sources_liquid_fraction"


def upgrade() -> None:
    """Allow a positive liquid fraction up to one on a run's volume declaration."""
    op.add_column(_TABLE, sa.Column("liquid_fraction", sa.Float(), nullable=True))
    op.create_check_constraint(_CHECK, _TABLE, "liquid_fraction > 0 AND liquid_fraction <= 1")


def downgrade() -> None:
    """Remove the liquid fraction declaration."""
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "liquid_fraction")
