"""Coverage for mammalian cell-culture units in the rolling baseline."""

import pytest
from sqlalchemy import create_engine, text

EXPECTED_UNITS = {
    "mM": ("millimolar", "concentration"),
    "10^6 cells/mL": ("million cells per milliliter", "cell_density"),
    "10^6 cell day/mL": (
        "million cell-days per milliliter",
        "integrated_cell_density",
    ),
    "pg/cell/day": ("picograms per cell per day", "specific_productivity"),
    "mOsm/kg": ("milliosmoles per kilogram", "osmolality"),
    "cP": ("centipoise", "viscosity"),
    "um": ("micrometer", "length"),
    "AU/mL": ("arbitrary units per milliliter", "activity_concentration"),
}


def test_cell_culture_symbols_fit_the_catalog_column():
    assert all(len(symbol) <= 20 for symbol in EXPECTED_UNITS)


def test_every_cell_culture_unit_declares_a_name_and_type():
    assert all(name and unit_type for name, unit_type in EXPECTED_UNITS.values())


@pytest.mark.integration
def test_rolling_baseline_contains_cell_culture_units(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    """
                    SELECT symbol, name, unit_type
                    FROM units
                    WHERE symbol = ANY(:symbols)
                    ORDER BY symbol
                    """
                ),
                {"symbols": sorted(EXPECTED_UNITS)},
            ).all()
        assert {symbol: (name, unit_type) for symbol, name, unit_type in rows} == (
            EXPECTED_UNITS
        )
    finally:
        engine.dispose()
