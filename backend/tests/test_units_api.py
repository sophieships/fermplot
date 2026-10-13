"""Tests for unit management endpoints."""

from datetime import datetime, timezone
from fractions import Fraction
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.api.endpoints import units
from app.db.database import SessionLocal
from app.schemas.units import UnitUpdate
from app.models.domain import AuditLog, Unit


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


def test_update_unit_updates_conversion_fields(http_request, principal_factory):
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
        request=http_request(method="PUT", path=f"/api/units/{fahrenheit.id}"),
        unit_id=fahrenheit.id,
        update=UnitUpdate(
            conversion_factor="5/9",
            conversion_offset="-160/9",
            base_unit_id=celsius.id,
        ),
        actor=principal_factory(),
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


@pytest.mark.parametrize(
    "base,links,cross_type,status,message",
    [
        ("edited", {}, False, 422, "itself as its base unit"),
        ("base", {}, True, 422, "Cannot chain unit_type"),
        ("base", {"base": "edited"}, False, 422, "would create a cycle"),
        ("base", {"base": "tail", "tail": "base"}, False, 422, "Unit base chain contains a cycle"),
        ("base", {"base": "missing"}, False, 422, "orphaned base_unit_id reference"),
        ("missing", {}, False, 404, "not found"),
    ],
    ids=["self", "cross-type", "indirect-cycle", "existing-cycle", "orphan", "missing-base"],
)
def test_update_unit_rejects_invalid_base_chains(
    base, links, cross_type, status, message, http_request, principal_factory
):
    catalog = {name: _make_unit(name) for name in ("edited", "base", "tail")}
    identifiers = {name: unit.id for name, unit in catalog.items()} | {"missing": uuid4()}
    if cross_type:
        catalog["edited"].unit_type = "mass"
    for child, parent in links.items():
        catalog[child].base_unit_id = identifiers[parent]
        catalog[child].base_unit = catalog.get(parent)
    db = MagicMock()
    db.get.side_effect = lambda model, identifier: next(
        (unit for unit in catalog.values() if unit.id == identifier), None
    )

    with pytest.raises(HTTPException) as exc:
        units.update_unit(
            request=http_request(method="PUT"),
            unit_id=identifiers["edited"],
            update=UnitUpdate(conversion_factor=1.0, base_unit_id=identifiers[base]),
            actor=principal_factory(),
            db=db,
        )
    assert exc.value.status_code == status
    assert message in exc.value.detail
    db.commit.assert_not_called()


@pytest.fixture
def milligram_audit(requires_postgres, api_client, principal_factory):
    with SessionLocal() as db:
        base = Unit(symbol="audit-g", name="audit gram", unit_type="audit_mass")
        db.add(base)
        db.flush()
        unit = Unit(
            symbol="audit-mg", name="audit milligram", unit_type="audit_mass",
            base_unit_id=base.id,
        )
        unit.set_conversion_factor(Fraction(1, 1000))
        db.add(unit)
        db.commit()
        ids = base.id, unit.id
    admin = principal_factory(
        display_name="Platform Admin", principal_type="user", platform_roles=["admin"]
    )
    return api_client(principal=admin), ids


def _unit_audit_rows(unit_id):
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(
                AuditLog.target_type == "unit", AuditLog.target_id == str(unit_id)
            )
        ).all()


@pytest.mark.integration
def test_update_unit_records_the_admin_and_previous_factor(milligram_audit):
    client, (base_id, unit_id) = milligram_audit

    response = client.put(f"/api/units/{unit_id}", json={"conversion_factor": "0.01"})

    assert response.status_code == 200, response.text
    (row,) = _unit_audit_rows(unit_id)
    assert row.actor == "Platform Admin"
    assert row.action == "update"
    assert row.workspace_id is None
    assert row.request_id == response.headers["X-Request-ID"]
    assert row.before_json == {
        "symbol": "audit-mg",
        "base_unit_id": str(base_id),
        "conversion_factor": "1/1000",
        "conversion_offset": None,
    }
    assert row.after_json == {
        "symbol": "audit-mg",
        "base_unit_id": str(base_id),
        "conversion_factor": "1/100",
        "conversion_offset": None,
    }


@pytest.mark.integration
def test_rejected_unit_update_records_no_audit_row(milligram_audit):
    client, (_, unit_id) = milligram_audit

    response = client.put(f"/api/units/{unit_id}", json={"base_unit_id": str(unit_id)})

    assert response.status_code == 422
    assert _unit_audit_rows(unit_id) == []
    with SessionLocal() as db:
        assert db.get(Unit, unit_id).conversion_factor_exact == "1/1000"


def test_update_unit_requires_factor_when_base_unit_set(http_request, principal_factory):
    base = _make_unit("°C", name="Celsius")
    unit = _make_unit("°F", name="Fahrenheit", base_unit_id=base.id, base_unit=base)
    db = MagicMock()
    db.get.side_effect = lambda model, identifier: {unit.id: unit, base.id: base}.get(identifier)

    with pytest.raises(HTTPException) as exc:
        units.update_unit(
            request=http_request(method="PUT"),
            unit_id=unit.id,
            update=UnitUpdate(conversion_offset=1.0),
            actor=principal_factory(),
            db=db,
        )
    assert exc.value.status_code == 422
    assert "conversion_factor is required" in exc.value.detail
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
    assert UnitUpdate(conversion_factor=9007199254740993).factor_ratio == Fraction(9007199254740993)
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_factor=True)
    with pytest.raises(ValidationError, match="cannot be a boolean"):
        UnitUpdate(conversion_offset=False)


def test_unit_update_rejects_zero_factor_written_as_text():
    with pytest.raises(ValidationError, match="conversion_factor must be non-zero"):
        UnitUpdate(conversion_factor="0/5")
