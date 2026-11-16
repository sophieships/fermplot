"""The preview digest: what changes it and what leaves it as it was (#2036)."""

from fractions import Fraction
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db import database as database_module
from app.db.database import engine
from app.models.domain import MeasurementType, Role, ServicePrincipal, ServicePrincipalRole, Unit
from app.services import source_file_preview
from tests.layout_profile_fixtures import CONTROLLER_GERMAN, HOURS, document, stress_bytes, value
from tests.upload_fixtures import _preview, _previewed, _staged, previewing as previewing

pytestmark = pytest.mark.integration


def test_the_preview_digest_follows_the_file_the_profile_the_zone_and_each_pinned_entry(
    previewing, client
):
    content = stress_bytes("controller_semicolon_german.csv")
    staged_id = _staged(client, previewing, "export.csv", content)

    def digest(staged=staged_id, profile=CONTROLLER_GERMAN, timezone="Europe/Berlin") -> str:
        return _previewed(client, previewing, staged, profile, timezone)["preview_digest"]

    def change(model, field, value, **match) -> None:
        with Session(engine) as db:
            row = db.query(model).filter_by(**match).one()
            setattr(row, field, value)
            db.commit()

    first = digest()
    assert digest() == first
    assert digest(_staged(client, previewing, "again.csv", content)) == first
    assert digest(_staged(client, previewing, "e.csv", content.replace(b"48,9", b"48,8"))) != first
    assert digest(profile={**CONTROLLER_GERMAN, "number": {"decimal": ",", "missing": ["-"]}}) != (
        first
    )
    assert digest(timezone="UTC") != first

    change(MeasurementType, "method", "unrelated", code="od_600")
    with Session(engine) as db:
        grams = db.query(Unit).filter_by(symbol="g/L").one()
        db.add(Unit(id=uuid4(), symbol="kg/L", name="kg/L", unit_type=grams.unit_type))
        db.commit()
    assert digest() == first

    change(MeasurementType, "method", "probe", code="temperature")
    pinned_metric = digest()
    assert pinned_metric != first

    with Session(engine) as db:
        percent = db.query(Unit).filter_by(symbol="%").one()
        tenth = Unit(id=uuid4(), symbol="‰", name="per mille", unit_type=percent.unit_type)
        tenth.base_unit_id = percent.id
        tenth.set_conversion_factor(Fraction(1, 10))
        db.add(tenth)
        db.commit()
    assert digest() not in {first, pinned_metric}


def _catalogue_admin(headers: dict[str, str]) -> None:
    with Session(engine) as db:
        service = db.scalars(
            select(ServicePrincipal).where(
                ServicePrincipal.api_key_hash == sha256_hex(headers["X-Api-Key"].encode())
            )
        ).one()
        admin = db.scalar(select(Role.id).where(Role.name == "admin"))
        db.add(ServicePrincipalRole(service_principal_id=service.id, role_id=admin))
        db.commit()


def test_the_preview_digest_follows_each_bound_metric_as_stored(previewing, client):
    _catalogue_admin(previewing)
    staged_id = _staged(client, previewing, "glucose.csv", b"Time (h),Glucose (g/L)\n0,1\n1,2\n")
    profile = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()])

    def edited(code: str, **fields) -> str:
        response = client.put(f"/api/metrics/{code}", json=fields, headers=previewing)
        assert response.status_code == 200, response.text
        return _previewed(client, previewing, staged_id, profile, "UTC")["preview_digest"]

    first = edited("glucose", quantity_kind="concentration", species="glucose")
    species = edited("glucose", species="fructose")
    kind = edited("glucose", quantity_kind="amount_in_vessel")
    name = edited("glucose", display_name="Fructose amount")
    unbound = edited("od_600", description="Edited")

    metric = _previewed(client, previewing, staged_id, profile, "UTC")["series"][0]["binding"]
    assert metric["metric"]["code"] == "glucose"
    assert len({first, species, kind, name}) == 4
    assert unbound == name


def test_a_preview_shows_and_digests_the_catalogue_of_one_snapshot(
    previewing, client, monkeypatch
):
    staged_id = _staged(client, previewing, "glucose.csv", b"Time (h),Glucose (g/L)\n0,1\n1,2\n")
    profile = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()])
    reading = source_file_preview.metric_row_fingerprints

    def edited_mid_request(db):
        with Session(engine) as writer:
            glucose = writer.scalars(
                select(MeasurementType).where(MeasurementType.code == "glucose")
            ).one()
            glucose.name, glucose.species = "Fructose concentration", "fructose"
            writer.commit()
        return reading(db)

    before = _previewed(client, previewing, staged_id, profile, "UTC")
    with monkeypatch.context() as patch:
        patch.setattr(source_file_preview, "metric_row_fingerprints", edited_mid_request)
        raced = _previewed(client, previewing, staged_id, profile, "UTC")
    after = _previewed(client, previewing, staged_id, profile, "UTC")

    shown = [preview["series"][0]["binding"]["metric"]["name"] for preview in (before, raced, after)]
    assert shown == ["Glucose concentration", "Glucose concentration", "Fructose concentration"]
    assert raced["preview_digest"] == before["preview_digest"] != after["preview_digest"]


def test_a_preview_whose_catalogue_snapshot_runs_out_of_budget_is_unavailable(
    previewing, client, monkeypatch
):
    staged_id = _staged(client, previewing, "glucose.csv", b"Time (h),Glucose (g/L)\n0,1\n1,2\n")
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", 60)
    reading = source_file_preview.metric_row_fingerprints

    def sleep_past_the_statement_deadline(db):
        db.execute(text("SELECT pg_sleep(0.5)"))
        return reading(db)

    monkeypatch.setattr(
        source_file_preview, "metric_row_fingerprints", sleep_past_the_statement_deadline
    )
    profile = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()])
    refused = _preview(client, previewing, staged_id, profile, "UTC")
    assert refused.status_code == 503
    assert refused.json() == {"detail": {"code": "scientific_read_unavailable"}}
    assert refused.headers["cache-control"] == "private, no-store"
    assert refused.headers["retry-after"] == "1"
