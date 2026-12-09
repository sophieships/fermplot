"""Register viable-cell balance output units.

Alpha needs no corpus reload. The output units start new conversion trees, so existing
observation unit evidence stays valid. Register the pilot catalog plan again after the
catalog changes. Downgrade keeps the units and any references written since upgrade.
"""

import sqlalchemy as sa

from alembic import op

revision = "viable_cell_units_20261209"
down_revision = "run_anomaly_profile_20261209"
branch_labels = None
depends_on = None

_UNITS = (
    ("cells·day", "cell-days", "integrated_cell_count"),
    ("pmol/cell/day", "picomoles per cell per day", "cell_specific_molar_rate"),
)


def upgrade() -> None:
    """Add the catalog units pinned by viable-cell response definitions."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    for symbol, name, kind in _UNITS:
        params = {"symbol": symbol, "name": name, "kind": kind}
        present = bind.execute(
            sa.text("SELECT id FROM units WHERE symbol = :symbol"), params
        ).scalar_one_or_none()
        if present is None:
            bind.execute(
                sa.text(
                    "INSERT INTO units (symbol, name, unit_type) VALUES (:symbol, :name, :kind)"
                ),
                params,
            )
        bind.execute(
            sa.text("""
            SELECT id FROM units
            WHERE symbol = :symbol AND unit_type = :kind AND base_unit_id IS NULL
            """),
            params,
        ).scalar_one()


def downgrade() -> None:
    """Keep calculation units referenced by response specs."""
