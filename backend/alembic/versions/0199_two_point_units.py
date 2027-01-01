"""Register standalone time, rate and concentration integral units.

Alpha needs no corpus reload. Downgrade keeps units that declarations may reference.
"""

import sqlalchemy as sa
from alembic import op

revision = "two_point_units_20261231"
down_revision = "source_removal_20261231"
branch_labels = None
depends_on = None

_UNITS = (
    ("h", "Hour", "time"),
    ("cells·day/L", "Cell days per liter", "cell_density_time"),
    ("g·h/L", "Gram hours per liter", "mass_concentration_time"),
    ("mM·h", "Millimolar hours", "molar_concentration_time"),
    ("AU/h", "Absorbance units per hour", "absorbance_rate"),
    ("mM/h", "Millimolar per hour", "molar_concentration_rate"),
    ("cells/L/h", "Cells per liter per hour", "cell_density_rate"),
    ("10^6 cells/mL/h", "Million cells per milliliter per hour", "cell_density_rate"),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    for symbol, name, kind in _UNITS:
        claims = bind.execute(
            sa.text("""
            SELECT symbol, base_unit_id FROM units WHERE trim(symbol) = :symbol
            UNION ALL SELECT alias, unit_id FROM unit_aliases WHERE trim(alias) = :symbol
        """),
            {"symbol": symbol},
        ).all()
        if claims:
            if claims != [(symbol, None)]:
                raise RuntimeError(f"Resolve conflicting catalog claims for {symbol}")
            continue
        bind.execute(
            sa.text("""
            INSERT INTO units (symbol,name,unit_type) VALUES (:symbol,:name,:kind)
        """),
            {"symbol": symbol, "name": name, "kind": kind},
        )


def downgrade() -> None:
    """Keep the calculation units and their references."""
