"""Tests for unit management endpoints."""

from datetime import datetime, timezone
from fractions import Fraction
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.endpoints import units
from app.schemas.units import UnitUpdate
from app.models.domain import Unit


def _make_unit(symbol: str, **overrides) -> Unit:
    unit = Unit(
        id=overrides.get("id", uuid4()),
        symbol=symbol,
        name=overrides.get("name", symbol),
        unit_type=overrides.get("unit_type", "temperature"),
        base_unit_id=overrides.get("base_unit_id"),
        created_at=overrides.get("created_at", datetime.now(timezone.utc)),
        updated_at=overrides.get("updated_at", datetime.now(timezone.utc)),
    )
    unit.set_conversion_factor(overrides.get("conversion_factor"))
    unit.set_conversion_offset(overrides.get("conversion_offset"))
    unit.base_unit = overrides.get("base_unit")
    return unit


def test_list_units_returns_conversion_metadata(http_request, principal_factory):
    celsius = _make_unit("°C", name="Celsius")
    fahrenheit = _make_unit(
        "°F",
        name="Fahrenheit",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit_id=celsius.id,
        base_unit=celsius,
    )

    db = MagicMock()
    db.query.return_value.order_by.return_value.all.return_value = [celsius, fahrenheit]

    response = units.list_units(
        request=http_request(),
        actor=principal_factory(),
        db=db,
    )

    assert [item.symbol for item in response] == ["°C", "°F"]
    assert response[1].conversion_factor == 5 / 9
    assert response[1].conversion_offset == -160 / 9
    assert response[1].conversion_factor_exact == "5/9"
    assert response[1].conversion_offset_exact == "-160/9"


def test_get_unit_returns_base_unit_chain(http_request, principal_factory):
    celsius = _make_unit("°C", name="Celsius")
    fahrenheit = _make_unit(
        "°F",
        name="Fahrenheit",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit_id=celsius.id,
        base_unit=celsius,
    )

    db = MagicMock()
    db.get.return_value = fahrenheit

    response = units.get_unit(
        request=http_request(path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        actor=principal_factory(),
        db=db,
    )

    assert response.symbol == "°F"
    assert [item.symbol for item in response.base_unit_chain] == ["°C"]


def test_unit_update_rejects_empty_payload():
    with pytest.raises(ValidationError, match="At least one conversion field"):
        UnitUpdate()


def test_unit_update_rejects_zero_conversion_factor():
    with pytest.raises(ValidationError, match="conversion_factor must be non-zero"):
        UnitUpdate(conversion_factor=0)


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


def test_unit_update_rejects_zero_factor_written_as_text():
    with pytest.raises(ValidationError, match="conversion_factor must be non-zero"):
        UnitUpdate(conversion_factor="0/5")
