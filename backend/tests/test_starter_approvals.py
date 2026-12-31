"""Approval scope, audit and fresh-install coverage on the migrated catalogue."""

import json

import pytest
from click.testing import CliRunner
from sqlalchemy import delete, select

from app.db.bootstrap_admin import bootstrap_admin
from app.db.database import SessionLocal
from app.db.development_database import CANONICAL_UNIT_PLANS
from app.db.rate_activation import LINEAR_METRICS, LOG_LINEAR_METRICS
from app.db.seeds.metrics import get_metrics
from app.db.seeds.runner import cli
from app.db.seeds.starter import STARTER
from app.models.domain import (
    AuditLog,
    MeasurementType,
    RetainedStorageCapacity,
    ScientificStorageBudget,
    Unit,
    UnitAlias,
)
from app.services.pilot_plan_selection import active_plan, current_plan
from app.services.retained_catalogue import load_catalogue
from app.services.scientific_catalog import read_catalog_epoch, unit_evidence_fingerprints
from tests.factories.platform_admins import commit_platform_admin
from tests.factories.users import OPERATOR_EMAIL, OPERATOR_PASSWORD

pytestmark = pytest.mark.integration


def _seed():
    result = CliRunner().invoke(cli, ["metrics", "--starter"])
    assert result.exit_code == 0, result.output


@pytest.fixture
def installed(requires_postgres):
    with SessionLocal() as db:
        db.execute(
            delete(MeasurementType).where(
                MeasurementType.code.in_([item["code"] for item in get_metrics()])
            )
        )
        db.commit()
    _seed()
    with SessionLocal() as db:
        active = active_plan(db)
        assert active is not None
        return active.registration.id


def test_every_shipped_metric_has_a_release_decision_and_the_reviewed_rates(installed):
    with SessionLocal() as db:
        metrics, units, _, _, plan, _ = load_catalogue(db, installed)
        decisions = json.loads(STARTER.read_text())
        assert set(decisions["metrics"]) == {metric.code for metric in metrics.values()}
        assert set(decisions["units"]) == {unit.symbol for unit in units.values()} - {"1/h"}
        expected = {}
        for path in CANONICAL_UNIT_PLANS:
            expected.update(json.loads(path.read_text())["units"])
        approved = {
            metrics[m.metric_id].code: units[m.canonical_unit_id].symbol for m in plan.metrics
        }
        assert approved == {code: symbol for code, symbol in decisions["metrics"].items() if symbol}
        assert {code: approved.get(code) for code in expected} == expected
        assert {
            metrics[m.metric_id].code: (rate.fit, units[rate.output_unit_id].symbol)
            for m in plan.metrics
            for rate in m.rate_approvals or ()
        } == {
            **dict.fromkeys(LINEAR_METRICS, ("linear", "g/L/h")),
            **dict.fromkeys(LOG_LINEAR_METRICS, ("log_linear", "1/h")),
        }
        assert {
            metrics[m.metric_id].code for m in plan.metrics if m.absent_unit == "adopt_canonical"
        } == {"ph", "od_600"}


def test_first_lab_workspace_can_retain_calculations_and_keeps_its_limits(installed, monkeypatch):
    monkeypatch.setenv("FERMPLOT_LAB_INSTALL", "1")
    with SessionLocal() as db:
        created = bootstrap_admin(
            db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD
        )
        assert db.get_one(RetainedStorageCapacity, 1).minimum_free_bytes > 0
        budget = db.get_one(ScientificStorageBudget, created.workspace_id)
        assert budget.retained_limit_bytes > budget.accounted_bytes
        budget.retained_limit_bytes //= 2
        changed = budget.retained_limit_bytes
        db.commit()
        bootstrap_admin(db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD)
        assert (
            db.get_one(ScientificStorageBudget, created.workspace_id).retained_limit_bytes
            == changed
        )


def test_drift_suspends_only_affected_inputs_and_cannot_be_laundered_by_approval(
    installed, api_client
):
    client = api_client(principal=commit_platform_admin("Catalog Admin"))
    with SessionLocal() as db:
        db.add(Unit(symbol="local", name="Local count", unit_type="count"))
        grams = db.scalars(select(Unit).where(Unit.symbol == "g/L")).one()
        db.add(UnitAlias(unit_id=grams.id, alias="gram per litre"))
        db.add(
            Unit(
                symbol="local-g/L",
                name="Local concentration",
                unit_type=grams.unit_type,
                base_unit_id=grams.id,
                conversion_factor_numerator=2,
                conversion_factor_denominator=1,
            )
        )
        db.commit()
    edited = client.put("/api/metrics/glucose", json={"alternative_names": ["Residual sugar"]})
    assert edited.status_code == 200, edited.text
    assert client.get("/api/metrics/glucose").json()["calculation"]["status"] == "approved"
    with SessionLocal() as db:
        db.scalars(
            select(Unit).where(Unit.symbol == "mg/L")
        ).one().conversion_factor_denominator = 500
        db.scalars(select(Unit).where(Unit.symbol == "pH")).one().unit_type = "test"
        db.commit()
        assert not unit_evidence_fingerprints(db).adopt_canonical.get(
            str(db.scalar(select(MeasurementType.id).where(MeasurementType.code == "ph")))
        )
        metrics, _, _, _, kept, _ = load_catalogue(db, installed)
        current = {metrics[m.metric_id].code for m in kept.metrics}
        assert {"temperature", "od_600"} <= current
        assert not current.intersection({"glucose", "ph", "dry_cell_weight"})
    review = client.get("/api/metrics/ph").json()["calculation"]
    reply = client.post(
        "/api/metrics/ph/review",
        json={"review_digest": review["review_digest"], "absent_unit": "withhold"},
    )
    assert reply.status_code == 200, reply.text
    assert client.get("/api/metrics/glucose").json()["calculation"]["status"] == "pending"
    assert client.get("/api/metrics/od_600").json()["calculation"]["status"] == "approved"


def test_admin_reviews_exact_unit_and_reseeding_preserves_the_lab_choice(
    installed, api_client, principal_factory
):
    actor = commit_platform_admin("Calculation Admin")
    client = api_client(principal=actor)
    with SessionLocal() as db:
        unit = str(db.scalar(select(Unit.id).where(Unit.symbol == "mg/L")))
    response = client.post(
        "/api/metrics", json={"display_name": "Pigment", "default_unit_id": unit}
    )
    assert response.status_code == 201, response.text
    url = "/api/metrics/pigment"
    viewer = api_client(principal=principal_factory("viewer", roles=[]))
    review = viewer.get(url).json()["calculation"]
    assert (review["unit"], review["dimension"], review["status"]) == (
        "mg/L",
        "concentration",
        "pending",
    )
    choice = {"review_digest": review["review_digest"], "absent_unit": "adopt_canonical"}
    assert viewer.post(url + "/review", json=choice).status_code == 403
    api_client(principal=actor, client=client)
    assert client.put(url, json={"description": "Revised"}).status_code == 200
    assert client.post(url + "/review", json=choice).status_code == 409
    choice["review_digest"] = client.get(url).json()["calculation"]["review_digest"]
    reply = client.post(url + "/review", json=choice)
    assert reply.status_code == 200, reply.text
    with SessionLocal() as db:
        active = active_plan(db)
        assert active is not None
        selected = active.registration
        assert selected.id != installed
        audit = db.scalars(select(AuditLog).where(AuditLog.id == selected.audit_log_id)).one()
        assert audit.principal_id == actor.id
        assert unit_evidence_fingerprints(db).adopt_canonical[response.json()["id"]] == unit
        selection = selected.id
    _seed()
    with SessionLocal() as db:
        active = active_plan(db)
        assert active is not None and active.registration.id == selection
        assert any(
            m.rate_approvals
            for m in current_plan(db, active.registration, read_catalog_epoch(db)).metrics
        )
    assert client.get(url).json()["calculation"]["absent_unit"] == "adopt_canonical"
    assert client.put(url, json={"default_unit_id": None}).status_code == 200
    assert client.get(url).json()["calculation"]["status"] == "needs_unit"
