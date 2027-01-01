"""Approval scope, audit and fresh-install coverage on the migrated catalogue."""

import json
import os
from decimal import Decimal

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
from app.kernel.refusals import Refusal
from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditLog,
    MeasurementType,
    PilotCatalogueRegistration,
    RetainedStorageCapacity,
    ScientificStorageBudget,
    Unit,
    UnitAlias,
    User,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.balance.retained import ResponsePlanAdmission
from app.services.pilot_catalogue_plans import activate_registration
from app.services.pilot_plan_selection import active_plan, current_plan, registered_plan
from app.services.response_input_digests import ResponseCatalogue
from app.services.response_preview import check_preview_plan
from app.services.retained_catalogue import load_catalogue
from app.services.scientific_catalog import read_catalog_epoch, unit_evidence_fingerprints
from tests.factories.catalogue_metrics import approve_copper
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
        assert approved["airflow_vvm"] == "vvm"
        assert next(m for m in metrics.values() if m.code == "airflow_vvm").quantity_kind is None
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
                symbol="ug/L",
                name="Local concentration",
                unit_type=grams.unit_type,
                base_unit_id=grams.id,
                conversion_factor_numerator=2,
                conversion_factor_denominator=1,
            )
        )
        db.commit()
    with SessionLocal() as db:
        metrics, _, _, _, kept, _ = load_catalogue(db, installed)
        assert {"product_cell_content", "product_mass_fraction"} <= {
            metrics[m.metric_id].code for m in kept.metrics
        }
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


def test_unknown_metric_blocks_first_seed_with_its_code(requires_postgres):
    with SessionLocal() as db:
        db.execute(
            delete(MeasurementType).where(
                MeasurementType.code.in_([item["code"] for item in get_metrics()])
            )
        )
        db.add(MeasurementType(code="new_release_metric", name="Unreviewed addition"))
        db.commit()
    result = CliRunner().invoke(cli, ["metrics", "--starter"])
    assert result.exit_code == 1
    assert "Missing release decision" in result.output and "new_release_metric" in result.output
    with SessionLocal() as db:
        assert active_plan(db) is None


def test_low_space_keeps_administrator_and_prints_storage_command(installed, monkeypatch, capsys):
    monkeypatch.setenv("FERMPLOT_LAB_INSTALL", "1")
    actual = os.statvfs

    def limited(path):
        stats = list(actual(path))
        stats[4] = 1024
        return os.statvfs_result(stats)

    monkeypatch.setattr(os, "statvfs", limited)
    with SessionLocal() as db:
        created = bootstrap_admin(
            db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD
        )
    with SessionLocal() as db:
        assert db.get(User, created.user_id) is not None
        assert db.get(RetainedStorageCapacity, 1) is None
        assert db.get(ScientificStorageBudget, created.workspace_id) is None
    message = capsys.readouterr().err
    assert f"app.db.retained_storage --workspace {created.workspace_id}" in message
    assert "--apply" in message


def test_balance_target_conversion_is_checked_for_a_lab_metric(installed, api_client):
    client = api_client(principal=commit_platform_admin("Balance Admin"))
    with SessionLocal() as db:
        units = dict(db.execute(select(Unit.symbol, Unit.id)).all())
    added = client.post(
        "/api/metrics",
        json={
            "display_name": "Test bottle",
            "default_unit_id": str(units["kg"]),
            "quantity_kind": "bottle_mass",
        },
    )
    assert added.status_code == 201, added.text
    url = "/api/metrics/test_bottle"
    review = client.get(url).json()["calculation"]
    approved = client.post(
        url + "/review", json={"review_digest": review["review_digest"], "absent_unit": "withhold"}
    )
    assert approved.status_code == 200, approved.text
    with SessionLocal() as db:
        db.get_one(Unit, units["g"]).conversion_factor_denominator = 500
        db.commit()
        spec = ScientificSpecV1.model_validate(
            {
                "input": {"metric_id": added.json()["id"], "source_kind": "measurements"},
                "calculation": {"method": "max:v1"},
                "output": {"unit_id": units["kg"]},
            }
        )
        plan = active_plan(db)
        assert plan is not None
        with pytest.raises(Refusal) as stale:
            check_preview_plan(db, plan, read_catalog_epoch(db), spec)
        assert isinstance(stale.value.detail, dict)
        assert stale.value.detail["code"] == "pilot_plan_stale"
    assert client.get(url).json()["calculation"]["status"] == "pending"


def _activate_legacy(db, codes):
    original = active_plan(db)
    assert original is not None
    registration = original.registration
    plan = registered_plan(registration)
    ids = set(db.scalars(select(MeasurementType.id).where(MeasurementType.code.in_(codes))))
    metrics = [m for m in plan.metrics if m.metric_id in ids]
    plan = plan.model_copy(update={"metrics": metrics, "rate_units": None})
    # Old registrations covered the approved source trees, without balance targets.
    sources = {uid for m in metrics for uid in m.source_unit_ids}
    scope = ResponseCatalogue(
        db,
        db.scalars(select(Unit).where(Unit.id.in_(sources))),
        db.scalars(select(UnitAlias).where(UnitAlias.unit_id.in_(sources))),
    )
    dependencies = scope.plan_dependencies(plan, legacy=True)
    old = PilotCatalogueRegistration(
        plan=plan.model_dump(mode="json"),
        plan_digest="a" * 64,
        catalogue_digest=registration.catalogue_digest,
        catalogue_epoch=registration.catalogue_epoch,
        approved_catalogue={"digest": dependencies["digest"], "rows": dependencies["rows"]},
        reviewer=registration.reviewer,
        reviewed_at=registration.reviewed_at,
        operator_actor="Earlier operator",
        audit_log_id=registration.audit_log_id,
    )
    db.add(old)
    db.flush()
    activate_registration(
        db, old, operator="Earlier release", active=db.get_one(ActivePilotCataloguePlan, 1)
    )
    db.commit()
    return old


def test_partial_legacy_plan_keeps_its_percent_and_molar_inputs(installed):
    with SessionLocal() as db:
        old = _activate_legacy(db, ["inlet_o2_percent", "ammonia_conc"])
        db.add(Unit(symbol="local", name="Local count", unit_type="count"))
        db.commit()
        metrics, _, _, _, plan, _ = load_catalogue(db, old.id)
        assert {metrics[m.metric_id].code for m in plan.metrics} == {
            "inlet_o2_percent",
            "ammonia_conc",
        }
        db.scalars(select(Unit).filter_by(symbol="%")).one().unit_type = "changed"
        db.commit()
        kept = current_plan(db, old, read_catalog_epoch(db))
        assert [metrics[m.metric_id].code for m in kept.metrics] == ["ammonia_conc"]


@pytest.mark.parametrize("legacy", [False, True])
def test_editorial_changes_preserve_missing_unit_adoption(installed, legacy, api_client):
    with SessionLocal() as db:
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        if legacy:
            _activate_legacy(db, ["ph"])
        plan = active_plan(db)
        assert plan is not None
        metric.description = "Read before sampling"
        metric.valid_range_max = Decimal(10)
        db.commit()
        assert unit_evidence_fingerprints(db).adopt_canonical[str(metric.id)] == str(
            metric.default_unit_id
        )
        if not legacy:
            assert any(
                m.metric_id == metric.id
                for m in current_plan(db, plan.registration, read_catalog_epoch(db)).metrics
            )
        copper_unit = db.scalars(select(Unit.id).where(Unit.symbol == "mg/L")).one()
        approve_copper(api_client, copper_unit)
        assert unit_evidence_fingerprints(db).adopt_canonical[str(metric.id)] == str(
            metric.default_unit_id
        )
        db.get_one(Unit, metric.default_unit_id).unit_type = "changed"
        db.commit()
        assert str(metric.id) not in unit_evidence_fingerprints(db).adopt_canonical


def test_renewal_preserves_reviewed_sources_and_growth_fit(installed, api_client):
    client = api_client(principal=commit_platform_admin("Growth Admin"))
    url = "/api/metrics/dry_cell_weight"
    before = client.get(url).json()["calculation"]
    assert set(before["source_units"]) == {"g/L", "mg/L", "% w/v"}
    edited = client.put(url, json={"basis": "dry weight"})
    assert edited.status_code == 200, edited.text
    definition = client.get(url).json()
    review = definition["calculation"]
    assert review["status"] == "pending"
    reply = client.post(
        url + "/review", json={"review_digest": review["review_digest"], "absent_unit": "withhold"}
    )
    assert reply.status_code == 200, reply.text
    assert client.get(url).json()["calculation"]["source_units"] == before["source_units"]
    with SessionLocal() as db:
        units = dict(db.execute(select(Unit.symbol, Unit.id)).all())
        spec = ScientificSpecV1.model_validate(
            {
                "input": {"metric_id": definition["id"], "source_kind": "measurements"},
                "calculation": {
                    "method": "rate:v1",
                    "parameters": {"fit": "log_linear", "input_basis": {"unit_id": units["g/L"]}},
                },
                "output": {"unit_id": units["1/h"]},
            }
        )
        plan = active_plan(db)
        assert plan is not None
        admission = ResponsePlanAdmission(db, plan.registration, read_catalog_epoch(db))
        assert admission.spec_refusal(spec) is None


def test_legacy_adoption_is_not_carried_to_a_different_default(installed, api_client):
    with SessionLocal() as db:
        _activate_legacy(db, ["ph"])
        ph = db.scalars(select(MeasurementType).filter_by(code="ph")).one()
        unit = db.scalars(select(Unit.id).filter_by(symbol="mg/L")).one()
        ph.default_unit_id = unit
        db.commit()
        approve_copper(api_client, unit)
        assert str(ph.id) not in unit_evidence_fingerprints(db).adopt_canonical
