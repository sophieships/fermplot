"""Database enforcement of positive unit conversion factors."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

_INSERT = (
    "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
    "conversion_factor_numerator, conversion_factor_denominator) "
    "SELECT :symbol, :symbol, unit_type, id, :numerator, :denominator "
    "FROM units WHERE symbol = 'g/L'"
)
_SET = (
    "UPDATE units SET conversion_factor_numerator = :numerator, "
    "conversion_factor_denominator = 1 WHERE symbol = 'factor-mg/L'"
)
_REFUSED = ("23514", "chk_units_factor_ratio")


def _factors(engine) -> dict:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT symbol, conversion_factor_numerator, conversion_factor_denominator "
                "FROM units WHERE symbol LIKE 'factor-%'"
            )
        )
        return {row[0]: tuple(row[1:]) for row in rows}


def test_a_unit_factor_must_be_positive_on_insert_and_update(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        connection.execute(
            text(_INSERT), {"symbol": "factor-mg/L", "numerator": 1, "denominator": 1000}
        )

    assert _factors(engine) == {"factor-mg/L": (1, 1000)}
    for numerator in (0, -1):
        inserted = {"symbol": "factor-new", "numerator": numerator, "denominator": 1}
        assert _refused(engine, _INSERT, inserted) == _REFUSED
        assert _refused(engine, _SET, {"numerator": numerator}) == _REFUSED
    assert _factors(engine) == {"factor-mg/L": (1, 1000)}
