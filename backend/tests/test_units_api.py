"""Tests for unit management endpoints."""

from fractions import Fraction

import pytest
from pydantic import ValidationError

from app.db.database import SessionLocal
from app.models.domain import Unit
from app.schemas.units import UnitUpdate


@pytest.mark.integration
def test_units_are_read_with_exact_conversions_and_their_base_chain(
    requires_postgres, api_client, principal_factory
):
    with SessionLocal() as db:
        celsius = Unit(symbol="°C", name="Celsius", unit_type="temperature")
        db.add(celsius)
        db.flush()
        fahrenheit = Unit(
            symbol="°F", name="Fahrenheit", unit_type="temperature", base_unit_id=celsius.id
        )
        fahrenheit.set_conversion_factor(Fraction(5, 9))
        fahrenheit.set_conversion_offset(Fraction(-160, 9))
        db.add(fahrenheit)
        db.commit()
    client = api_client(principal=principal_factory("viewer"))

    listed = client.get("/api/units").json()
    by_symbol = {unit["symbol"]: unit for unit in listed}
    detail = client.get(f"/api/units/{by_symbol['°F']['id']}").json()

    assert [unit["symbol"] for unit in detail["base_unit_chain"]] == ["°C"]
    for unit in (by_symbol["°F"], detail):
        assert (unit["conversion_factor"], unit["conversion_offset"]) == (5 / 9, -160 / 9)
        assert (unit["conversion_factor_exact"], unit["conversion_offset_exact"]) == (
            "5/9",
            "-160/9",
        )


def test_unit_update_rejects_empty_payload():
    with pytest.raises(ValidationError, match="At least one conversion field"):
        UnitUpdate()


def test_unit_update_rejects_clearing_factor_while_base_unit_kept():
    with pytest.raises(ValidationError, match="Cannot clear conversion_factor"):
        UnitUpdate(conversion_factor=None)


def test_unit_update_allows_clearing_factor_and_base_together():
    update = UnitUpdate(conversion_factor=None, base_unit_id=None)

    assert update.conversion_factor is None
    assert update.base_unit_id is None
    assert {"conversion_factor", "base_unit_id"} <= update.model_fields_set


def test_unit_update_reads_a_json_number_as_its_shortest_decimal():
    update = UnitUpdate(conversion_factor=0.1, conversion_offset=-17.777778)

    assert update.factor_ratio == Fraction(1, 10)
    assert update.offset_ratio == Fraction(-8888889, 500000)


def test_unit_update_accepts_ratio_and_decimal_text():
    update = UnitUpdate(conversion_factor="5/9", conversion_offset=" 1e-3 ")

    assert update.factor_ratio == Fraction(5, 9)
    assert update.offset_ratio == Fraction(1, 1000)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("abc", "not a ratio or decimal number"),
        ("1/0", "not a ratio or decimal number"),
        ("", "cannot be empty"),
        ("1/100000000000000000000", "does not fit in bigint"),
        (float("inf"), "must be finite"),
    ],
)
def test_unit_update_rejects_unusable_ratios(value, message):
    with pytest.raises(ValidationError, match=message):
        UnitUpdate(conversion_factor=value)


def test_unit_update_keeps_a_json_integer_exact_and_rejects_booleans():
    assert UnitUpdate(conversion_factor=9007199254740993).factor_ratio == Fraction(9007199254740993)
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_factor=True)
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_offset=False)
