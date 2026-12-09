"""Exact calculation units for viable-cell balances."""

from app.core.quantity_kinds import CELL_DENSITY_ROOT, REPORTED_IVCD_ROOT
from app.models.domain import Unit

CELLS_PER_LITER = Unit(symbol="cells/L")
MILLION_CELLS_PER_MILLILITER = Unit(
    symbol=CELL_DENSITY_ROOT,
    base_unit=CELLS_PER_LITER,
    conversion_factor_numerator=1_000_000_000,
    conversion_factor_denominator=1,
)
CELL_DAYS_PER_LITER = Unit(symbol="cells·day/L")
MILLION_CELL_DAYS_PER_MILLILITER = Unit(
    symbol=REPORTED_IVCD_ROOT,
    base_unit=CELL_DAYS_PER_LITER,
    conversion_factor_numerator=1_000_000_000,
    conversion_factor_denominator=1,
)

CELL_HOURS = Unit(symbol="cells·h")
CELL_DAYS = Unit(
    symbol="cells·day",
    base_unit=CELL_HOURS,
    conversion_factor_numerator=24,
    conversion_factor_denominator=1,
)
GRAMS_PER_CELL_HOUR = Unit(symbol="g/(cell·h)")
PICOGRAMS_PER_CELL_DAY = Unit(
    symbol="pg/cell/day",
    base_unit=GRAMS_PER_CELL_HOUR,
    conversion_factor_numerator=1,
    conversion_factor_denominator=24_000_000_000_000,
)
MOLES_PER_CELL_HOUR = Unit(symbol="mol/(cell·h)")
PICOMOLES_PER_CELL_DAY = Unit(
    symbol="pmol/cell/day",
    base_unit=MOLES_PER_CELL_HOUR,
    conversion_factor_numerator=1,
    conversion_factor_denominator=24_000_000_000_000,
)
