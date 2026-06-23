"""Tests for unit management endpoints."""

from datetime import datetime, timezone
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


async def _call_update_unit(unit: Unit, db: MagicMock, update: UnitUpdate):
    return await units.update_unit(
        request=make_request(method="PUT", path=f"/api/units/{unit.id}"),
        unit_id=unit.id,
        update=update,
        actor=make_principal(),
        db=db,
    )


@pytest.mark.asyncio
async def test_update_unit_rejects_self_reference_base_unit():
    unit = _make_unit("°C", name="Celsius")

    db = MagicMock()
    db.get.return_value = unit

    with pytest.raises(HTTPException) as exc_info:
        await _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=unit.id),
        )

    assert exc_info.value.status_code == 422
    assert "itself as its base unit" in exc_info.value.detail
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_rejects_cross_type_base_unit_chain():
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
        await _call_update_unit(
            grams,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=celsius.id),
        )

    assert exc_info.value.status_code == 422
    assert "Cannot chain unit_type" in exc_info.value.detail
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_rejects_indirect_cycle_through_chain():
    # unit -> middle -> unit would form a cycle once the new edge is added.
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
        await _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=middle.id),
        )

    assert exc_info.value.status_code == 422
    assert "would create a cycle" in exc_info.value.detail
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_rejects_preexisting_cycle_in_base_chain():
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
        await _call_update_unit(
            edited,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=x.id),
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Unit base chain contains a cycle"
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_rejects_orphaned_base_unit_in_chain():
    target = _make_unit("A", name="A")
    # base_unit_id is set on the chain link, but the related row is missing.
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
        await _call_update_unit(
            target,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=broken.id),
        )

    assert exc_info.value.status_code == 422
    assert "orphaned base_unit_id reference" in exc_info.value.detail
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_returns_404_for_missing_base_unit():
    unit = _make_unit("°C", name="Celsius")
    missing_id = uuid4()

    db = MagicMock()

    def get_side_effect(model, identifier):
        if identifier == unit.id:
            return unit
        return None

    db.get.side_effect = get_side_effect

    with pytest.raises(HTTPException) as exc_info:
        await _call_update_unit(
            unit,
            db,
            UnitUpdate(conversion_factor=1.0, base_unit_id=missing_id),
        )

    assert exc_info.value.status_code == 404
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_unit_requires_factor_when_base_unit_set():
    base = _make_unit("°C", name="Celsius")
    # Pre-existing base_unit_id with conversion_factor cleared to None must 422.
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
        await _call_update_unit(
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
