"""A platform admin edits a unit's conversion metadata, its audit row and the catalogue epoch."""

from datetime import datetime
from fractions import Fraction
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development
from app.main import app
from app.models.domain import AuditLog, Unit
from tests.factories.catalogue_units import (
    add_rate_output,
    create_unit,
    set_base,
    unit_state,
)
from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration


@pytest.fixture
def admin(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Platform Admin"))


def _audit_rows(unit_id):
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog)
            .where(AuditLog.target_type == "unit", AuditLog.target_id == str(unit_id))
            .order_by(AuditLog.id)
        ).all()


def test_update_unit_sets_ratio_base_and_returns_chain(admin):
    root = create_unit("e-C")
    edited = create_unit("e-F")
    before = unit_state(edited)

    response = admin.put(
        f"/api/units/{edited}",
        json={"conversion_factor": "5/9", "conversion_offset": "-160/9", "base_unit_id": str(root)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["conversion_factor_exact"] == "5/9"
    assert body["conversion_offset_exact"] == "-160/9"
    assert [item["symbol"] for item in body["base_unit_chain"]] == ["e-C"]
    after = unit_state(edited)
    assert after.columns == (root, 5, 9, -160, 9)
    assert after.updated_at > before.updated_at
    assert datetime.fromisoformat(body["updated_at"]) == after.updated_at
    assert after.audit_rows == 1
    assert after.epoch == before.epoch + 1


@pytest.mark.parametrize(
    "base,links,cross_type,status,code",
    [
        ("edited", {}, False, 422, "unit_base_is_self"),
        ("base", {}, True, 422, "unit_type_mismatch"),
        ("base", {"base": "edited"}, False, 422, "unit_base_cycle"),
        ("base", {"base": "tail", "tail": "base"}, False, 422, "unit_base_chain_cycle"),
        ("missing", {}, False, 404, "base_unit_not_found"),
    ],
    ids=["self", "cross-type", "indirect-cycle", "existing-cycle", "missing-base"],
)
def test_update_unit_rejects_invalid_base_chains(admin, base, links, cross_type, status, code):
    ids = {
        "edited": create_unit("e-edit", unit_type="edit_other" if cross_type else "edit_test"),
        "base": create_unit("e-base"),
        "tail": create_unit("e-tail"),
        "missing": uuid4(),
    }
    for child, parent in links.items():
        set_base(ids[child], ids[parent])
    before = unit_state(ids["edited"])

    response = admin.put(
        f"/api/units/{ids['edited']}",
        json={"conversion_factor": 1.0, "base_unit_id": str(ids[base])},
    )

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert unit_state(ids["edited"]) == before
    assert before.audit_rows == 0


@pytest.mark.parametrize("factor", [0, "0/5", -1, "-5/9"])
@pytest.mark.parametrize("existing", [None, Fraction(1, 1000)], ids=["new", "edited"])
def test_update_unit_refuses_a_factor_that_is_not_positive(admin, factor, existing):
    root = create_unit("e-positive-root")
    unit = create_unit("e-positive", base=root if existing else None, factor=existing)
    before = unit_state(unit)
    body = {"conversion_factor": factor}
    if existing is None:
        body["base_unit_id"] = str(root)

    response = admin.put(f"/api/units/{unit}", json=body)

    assert response.status_code == 422, response.text
    assert response.json() == {
        "detail": {"code": "conversion_factor_not_positive", "field": "conversion_factor"}
    }
    assert unit_state(unit) == before
    assert before.audit_rows == 0


@pytest.mark.parametrize("numerator", [0, -1])
def test_database_refuses_a_unit_whose_factor_is_not_positive(requires_postgres, numerator):
    root = create_unit("e-db-root")

    with SessionLocal() as db, pytest.raises(IntegrityError) as refused:
        db.execute(
            text(
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "VALUES ('e-db', 'e-db', 'edit_test', :root, :numerator, 1)"
            ),
            {"root": root, "numerator": numerator},
        )

    assert refused.value.orig.diag.constraint_name == "chk_units_factor_ratio"
    with SessionLocal() as db:
        assert db.scalar(select(Unit.id).where(Unit.symbol == "e-db")) is None


def test_update_unit_requires_factor_when_base_unit_set(admin):
    root = create_unit("e-root")
    unit = create_unit("e-based", base=root)
    before = unit_state(unit)

    response = admin.put(f"/api/units/{unit}", json={"conversion_offset": 1.0})

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "code": "conversion_factor_required",
            "message": "A unit with a base unit requires a conversion factor.",
        }
    }
    assert unit_state(unit) == before


def test_update_unit_rate_unit_refusal(admin):
    output = create_unit("e-per-h")
    add_rate_output(output)
    before = unit_state(output)

    response = admin.put(f"/api/units/{output}", json={"conversion_factor": "2"})

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "code": "unit_chain_invalid",
            "reason": "root_transform",
            "unit_id": str(output),
            "message": "A root unit must describe the identity transform",
        }
    }
    assert unit_state(output) == before


def test_update_unit_refuses_a_changed_gas_reference_factor(admin):
    with SessionLocal() as db:
        unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "SL/min 20°C 1 atm")).one()

    response = admin.put(f"/api/units/{unit_id}", json={"conversion_factor": "2.5"})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "gas_catalog_invalid",
        "units": ["SL/min 20°C 1 atm"],
    }
    stored = unit_state(unit_id)
    assert stored.columns[1:3] == (8685000000000, 3481978166381)
    assert stored.audit_rows == 0


def test_update_unit_refuses_moving_milliliters_per_hour_under_molar_flow(admin):
    with SessionLocal() as db:
        molar_flow_id = db.scalar(select(Unit.id).where(Unit.symbol == "mol/h"))
        liters_per_hour = db.scalars(select(Unit.id).where(Unit.symbol == "L/h")).one()
        unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "mL/h")).one()

    response = admin.put(f"/api/units/{unit_id}", json={"base_unit_id": str(molar_flow_id)})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "gas_catalog_invalid", "units": ["mL/h"]}
    stored = unit_state(unit_id)
    assert stored.columns == (liters_per_hour, 1, 1000, None, None)
    assert stored.audit_rows == 0


def test_update_unknown_unit_is_404(admin):
    unit = create_unit("e-bystander")
    before = unit_state(unit)
    unknown = uuid4()

    response = admin.put(f"/api/units/{unknown}", json={"conversion_factor": "2"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "unit_not_found"}}
    assert unit_state(unit) == before
    assert _audit_rows(unknown) == []


def test_repeated_identical_unit_update_writes_nothing(admin):
    root = create_unit("e-g")
    unit = create_unit("e-mg", base=root, factor=Fraction(1, 1000))
    body = {"conversion_factor": "1/100"}

    first = admin.put(f"/api/units/{unit}", json=body)
    after_first = unit_state(unit)
    second = admin.put(f"/api/units/{unit}", json=body)
    after_second = unit_state(unit)

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert after_second == after_first
    assert after_second.audit_rows == 1


def test_factor_update_under_a_cycled_ancestor_chain(admin):
    upper = create_unit("e-upper")
    lower = create_unit("e-lower", base=upper, factor=Fraction(10))
    unit = create_unit("e-leaf", base=lower, factor=Fraction(1, 1000))
    set_base(upper, lower)
    before = unit_state(unit)

    response = admin.put(f"/api/units/{unit}", json={"conversion_factor": "1/100"})

    assert response.status_code == 500
    assert response.json() == {"detail": {"code": "unit_base_chain_cycle"}}
    assert unit_state(unit) == before


def test_dev_persona_can_edit_a_unit(requires_postgres, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with SessionLocal() as db:
        seed_development(db)
        db.commit()
    unit = create_unit("e-dev")

    with TestClient(app) as client:
        response = client.put(
            f"/api/units/{unit}",
            json={"conversion_factor": "1"},
            headers={"X-Dev-Persona": "workspace-administrator"},
        )

    assert response.status_code == 200, response.text
    assert unit_state(unit).audit_rows == 1


def test_update_unit_records_the_admin_and_previous_factor(admin):
    base_id = create_unit("audit-g", unit_type="audit_mass")
    unit_id = create_unit(
        "audit-mg", unit_type="audit_mass", base=base_id, factor=Fraction(1, 1000)
    )

    response = admin.put(f"/api/units/{unit_id}", json={"conversion_factor": "0.01"})

    assert response.status_code == 200, response.text
    (row,) = _audit_rows(unit_id)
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


def test_rejected_unit_update_records_no_audit_row(admin):
    base_id = create_unit("audit-g", unit_type="audit_mass")
    unit_id = create_unit(
        "audit-mg", unit_type="audit_mass", base=base_id, factor=Fraction(1, 1000)
    )

    response = admin.put(f"/api/units/{unit_id}", json={"base_unit_id": str(unit_id)})

    assert response.status_code == 422
    assert _audit_rows(unit_id) == []
    assert unit_state(unit_id).columns == (base_id, 1, 1000, None, None)
