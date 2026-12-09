"""Record the named quantity a study response was authored as.

``experiment_response_definitions`` gains ``quantity``, nullable text, with a check
allowing ``harvest_titer``. Every existing response keeps null and its spec. No spec
version, retained result or job goes stale, and alpha needs no corpus reload.

Downgrade drops the check and the column, losing which responses are harvest titers.
"""

import sqlalchemy as sa
from alembic import op

revision = "response_quantity_20261207"
down_revision = "run_volume_inputs_20261208"
branch_labels = None
depends_on = None

_TABLE = "experiment_response_definitions"
_CHECK = "chk_experiment_response_definitions_quantity"


def upgrade() -> None:
    """Add the nullable quantity column and its check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_TABLE, sa.Column("quantity", sa.Text(), nullable=True))
    op.create_check_constraint(_CHECK, _TABLE, "quantity IN ('harvest_titer')")


def downgrade() -> None:
    """Drop the check and the column."""
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "quantity")
