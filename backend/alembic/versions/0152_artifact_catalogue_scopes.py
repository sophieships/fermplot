"""Store the catalogue scopes consumed by saved time series.

Alpha needs no corpus reload. Saved artifacts captured before this revision keep
their run-edge epoch comparison until captured again. Downgrade refuses while
any artifact dependency carries catalogue scopes.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "catalogue_scopes_20261206"
down_revision = "opening_amounts_20261206"
branch_labels = None
depends_on = None

_TABLE = "artifact_dependencies"
_SHAPE = "chk_artifact_dep_catalogue_scope_shape"


def upgrade() -> None:
    """Allow a scope map on a run edge in place of its catalogue epoch."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_TABLE, sa.Column("catalogue_scopes", JSONB(none_as_null=True), nullable=True))
    op.create_check_constraint(
        _SHAPE,
        _TABLE,
        "catalogue_scopes IS NULL OR (edge_kind = 'run' AND catalogue_epoch IS NULL "
        "AND jsonb_typeof(catalogue_scopes) = 'object')",
    )


def downgrade() -> None:
    """Remove the scope map column while it carries no saved evidence."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_SHAPE, _TABLE, type_="check")
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM artifact_dependencies WHERE catalogue_scopes IS NOT NULL)")
    ):
        raise RuntimeError("Cannot downgrade with saved artifact catalogue scopes")
    op.drop_column(_TABLE, "catalogue_scopes")
