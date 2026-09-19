"""Tests for unit management endpoints."""

from datetime import datetime, timezone
from fractions import Fraction
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from app.api.endpoints import units
from app.schemas.auth import Principal
from app.schemas.units import UnitUpdate
from app.models.domain import Unit


def make_request(method: str = "GET", path: str = "/api/units") -> Request:
    """Build a minimal Starlette request for rate-limited endpoint tests."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def make_principal() -> Principal:
    """Build a principal for endpoint unit tests."""
    return Principal(
        id=uuid4(),
        display_name="test-actor",
        principal_type="service",
        roles=["admin"],
    )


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


def test_list_units_returns_conversion_metadata():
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
        request=make_request(),
        actor=make_principal(),
        db=db,
    )

    assert [item.symbol for item in response] == ["°C", "°F"]
    assert response[1].conversion_factor == 5 / 9
    assert response[1].conversion_offset == -160 / 9
    assert response[1].conversion_factor_exact == "5/9"
    assert response[1].conversion_offset_exact == "-160/9"


def test_get_unit_returns_base_unit_chain():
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
        request=make_request(path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        actor=make_principal(),
        db=db,
    )

    assert response.symbol == "°F"
    assert [item.symbol for item in response.base_unit_chain] == ["°C"]


def test_update_unit_updates_conversion_fields():
    celsius = _make_unit("°C", name="Celsius")
    fahrenheit = _make_unit("°F", name="Fahrenheit")

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == fahrenheit.id:
            return fahrenheit
        if identifier == celsius.id:
            return celsius
        return None

    db.get.side_effect = get_side_effect
    db.scalar.return_value = 0
    db.scalars.side_effect = [[], [celsius, fahrenheit]]

    response = units.update_unit(
        request=make_request(method="PUT", path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        update=UnitUpdate(
            conversion_factor="5/9",
            conversion_offset="-160/9",
            base_unit_id=celsius.id,
        ),
        actor=make_principal(),
        db=db,
    )

    assert fahrenheit.conversion_factor_ratio == Fraction(5, 9)
    assert fahrenheit.conversion_offset_ratio == Fraction(-160, 9)
    assert (
        fahrenheit.conversion_factor_numerator,
        fahrenheit.conversion_factor_denominator,
        fahrenheit.conversion_offset_numerator,
        fahrenheit.conversion_offset_denominator,
    ) == (5, 9, -160, 9)
    assert response.conversion_factor_exact == "5/9"
    assert response.conversion_offset_exact == "-160/9"
    assert fahrenheit.base_unit_id == celsius.id
    assert fahrenheit.base_unit is celsius
    db.commit.assert_called_once()
    db.refresh.assert_called_once_with(fahrenheit)
    assert [item.symbol for item in response.base_unit_chain] == ["°C"]


def _call_update_unit(unit: Unit, db: MagicMock, update: UnitUpdate):
    return units.update_unit(
        request=make_request(method="PUT", path=f"/api/units/{unit.id}"),
        unit_id=unit.id,
        update=update,
        actor=make_principal(),
        db=db,
    )


def test_update_unit_rejects_self_reference_base_unit():
    unit = _make_unit("°C", name="Celsius")

    db = MagicMock()
    db.get.return_value = unit

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=unit.id),
        )

    assert exc_info.value.status_code == 422
    assert "itself as its base unit" in exc_info.value.detail
    db.commit.assert_not_called()


def test_update_unit_rejects_cross_type_base_unit_chain():
    grams = _make_unit("g", name="Grams", unit_type="mass")
    celsius = _make_unit("°C", name="Celsius", unit_type="temperature")

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == grams.id:
            return grams
        if identifier == celsius.id:
            return celsius
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            grams,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=celsius.id),
        )

    assert exc_info.value.status_code == 422
    assert "Cannot chain unit_type" in exc_info.value.detail
    db.commit.assert_not_called()


def test_update_unit_rejects_indirect_cycle_through_chain():
    unit = _make_unit("A", name="A")
    middle = _make_unit("B", name="B", base_unit_id=unit.id, base_unit=unit)

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == unit.id:
            return unit
        if identifier == middle.id:
            return middle
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=middle.id),
        )

    assert exc_info.value.status_code == 422
    assert "would create a cycle" in exc_info.value.detail
    db.commit.assert_not_called()


def test_update_unit_rejects_preexisting_cycle_in_base_chain():
    # X <-> Y already loop and do not pass through the edited unit Z, so the
    # `seen` guard (not the "would create a cycle" guard) must trip first.
    edited = _make_unit("Z", name="Z")
    x = _make_unit("X", name="X")
    y = _make_unit("Y", name="Y", base_unit_id=x.id, base_unit=x)
    x.base_unit_id = y.id
    x.base_unit = y

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == edited.id:
            return edited
        if identifier == x.id:
            return x
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            edited,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=x.id),
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Unit base chain contains a cycle"
    db.commit.assert_not_called()


def test_update_unit_rejects_orphaned_base_unit_in_chain():
    target = _make_unit("A", name="A")
    broken = _make_unit("B", name="B", base_unit_id=uuid4())
    broken.base_unit = None

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == target.id:
            return target
        if identifier == broken.id:
            return broken
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            target,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=broken.id),
        )

    assert exc_info.value.status_code == 422
    assert "orphaned base_unit_id reference" in exc_info.value.detail
    db.commit.assert_not_called()


def test_update_unit_returns_404_for_missing_base_unit():
    unit = _make_unit("°C", name="Celsius")
    missing_id = uuid4()

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == unit.id:
            return unit
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=missing_id),
        )

    assert exc_info.value.status_code == 404
    db.commit.assert_not_called()


def test_update_unit_requires_factor_when_base_unit_set():
    base = _make_unit("°C", name="Celsius")
    unit = _make_unit("°F", name="Fahrenheit", base_unit_id=base.id, base_unit=base)

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == unit.id:
            return unit
        if identifier == base.id:
            return base
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_offset=1.0),
        )

    assert exc_info.value.status_code == 422
    assert "conversion_factor is required" in exc_info.value.detail
    db.commit.assert_not_called()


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
    assert UnitUpdate(conversion_factor=9007199254740993).factor_ratio == Fraction(
        9007199254740993
    )
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_factor=True)
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_offset=False)


def test_unit_update_rejects_zero_factor_written_as_text():
    with pytest.raises(ValidationError, match="conversion_factor must be non-zero"):
        UnitUpdate(conversion_factor="0/5")
