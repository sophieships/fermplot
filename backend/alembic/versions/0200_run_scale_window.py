"""Keep the declared equipment window with its run.

Alpha needs no corpus reload.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "run_scale_window_20261231"
down_revision = "two_point_units_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("scale_window", JSONB(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM runs WHERE scale_window IS NOT NULL)")
    ):
        raise RuntimeError("Remove saved equipment windows before downgrading.")
    op.drop_column("runs", "scale_window")
