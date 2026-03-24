"""Tests for unit management endpoints."""

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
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
        conversion_factor=overrides.get("conversion_factor"),
        conversion_offset=overrides.get("conversion_offset"),
        base_unit_id=overrides.get("base_unit_id"),
        created_at=overrides.get("created_at", datetime.now(timezone.utc)),
        updated_at=overrides.get("updated_at", datetime.now(timezone.utc)),
    )
    unit.base_unit = overrides.get("base_unit")
    return unit


@pytest.mark.asyncio
async def test_list_units_returns_conversion_metadata():
    celsius = _make_unit("°C", name="Celsius")
    fahrenheit = _make_unit(
        "°F",
        name="Fahrenheit",
        conversion_factor=5 / 9,
        conversion_offset=-17.777778,
        base_unit_id=celsius.id,
        base_unit=celsius,
    )

    db = MagicMock()
    db.query.return_value.order_by.return_value.all.return_value = [celsius, fahrenheit]

    response = await units.list_units(
        request=make_request(),
        actor=make_principal(),
        db=db,
    )

    assert [item.symbol for item in response] == ["°C", "°F"]
    assert response[1].conversion_factor == pytest.approx(5 / 9)
    assert response[1].conversion_offset == pytest.approx(-17.777778)


@pytest.mark.asyncio
async def test_get_unit_returns_base_unit_chain():
    celsius = _make_unit("°C", name="Celsius")
    fahrenheit = _make_unit(
        "°F",
        name="Fahrenheit",
        conversion_factor=5 / 9,
        conversion_offset=-17.777778,
        base_unit_id=celsius.id,
        base_unit=celsius,
    )

    db = MagicMock()
    db.get.return_value = fahrenheit

    response = await units.get_unit(
        request=make_request(path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        actor=make_principal(),
        db=db,
    )

    assert response.symbol == "°F"
    assert [item.symbol for item in response.base_unit_chain] == ["°C"]


@pytest.mark.asyncio
async def test_update_unit_updates_conversion_fields():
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

    response = await units.update_unit(
        request=make_request(method="PUT", path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        update=UnitUpdate(
            conversion_factor=5 / 9,
            conversion_offset=-17.777778,
            base_unit_id=celsius.id,
        ),
        actor=make_principal(),
        db=db,
    )

    assert fahrenheit.conversion_factor == pytest.approx(5 / 9)
    assert fahrenheit.conversion_offset == pytest.approx(-17.777778)
    assert fahrenheit.base_unit_id == celsius.id
    assert fahrenheit.base_unit is celsius
    db.commit.assert_called_once()
    db.refresh.assert_called_once_with(fahrenheit)
    assert [item.symbol for item in response.base_unit_chain] == ["°C"]
