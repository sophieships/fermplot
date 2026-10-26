"""Public unitless review keeps missing units withheld until scoped explicit consent."""

import json
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.auth import require_auth
from app.core.authorization import get_authorization_context
from app.db.database import SessionLocal
from app.main import app
from app.models.domain import (
    AuditLog,
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    Run,
    Unit,
    UnitAlias,
    IngestionJob,
    DataSource,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.scientific_eligibility import REVIEW_KEY
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = pytest.mark.integration


def register_unitless_plan(codes):
    """Activate a synthetic catalogue plan approving only ``codes`` as dimensionless."""
    with SessionLocal() as db:
        metrics = db.scalars(select(MeasurementType)).all()
        plan = PilotCataloguePlan.model_validate_json(json.dumps(
            {
                "schema_version": 1,
                "expected_catalogue_digest": catalogue_snapshot(
                    metrics, db.scalars(select(Unit)).all(), db.scalars(select(UnitAlias)).all()
                )["catalogue_digest"],
                "reviewer": "Synthetic unit review fixture",
                "reviewed_at": datetime.now(timezone.utc).isoformat(),
                "metrics": [
                    {
                        "metric_id": str(metric.id),
                        "canonical_unit_id": None,
                        "dimensionless": True,
                        "source_unit_ids": [],
                        "rationale": "Explicit synthetic unitless catalogue approval",
                    }
                    for metric in metrics
                    if metric.code in codes
                ],
            }
        ))
        register_pilot_plan(db, plan=plan, operator="unit review test", activate=True)
        db.commit()


@pytest.fixture
def unitless(requires_postgres, monkeypatch, tmp_path, client, principal_factory, request):
    options = getattr(request, "param", {})
    sample = options.get("sample", False)
    approved = options.get("approved", ("ph", "od_600"))
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "uploads"))
    with SessionLocal() as db:
        metrics = db.scalars(
            select(MeasurementType).where(MeasurementType.code.in_(("ph", "od_600")))
        ).all()
        assert len(metrics) == 2
        for metric in metrics:
            metric.is_reviewed = True
        if sample:
            canonical = {
                "product": "kg",
                "do": "%",
                "glucose_delivered": "kg",
                "feed_delivered": "kg",
                "cer": "mmol/L*hr",
                "vessel_weight": "kg",
                "temperature": "C",
                "agitation": "RPM",
                "base_weight": "kg",
                "vessel_volume": "L",
                "glucose": "g/L",
                "dry_cell_weight": "g/L",
                "product_concentration": "g/L",
                "productivity": "g/L/h",
                "yield": "%",
            }
            for code, symbol in canonical.items():
                metric = db.scalars(
                    select(MeasurementType).where(MeasurementType.code == code)
                ).one()
                metric.default_unit_id = db.scalars(
                    select(Unit.id).where(Unit.symbol == symbol)
                ).one()
                metric.is_reviewed = True
        db.commit()
    run_id = UUID(create_run("unitless first upload"))
    csv = "Time (h),OD 600,pH\n0,0.1,7\n1,0.2,6.8\n"
    if sample:
        csv = (Path(__file__).parents[1] / "sample-data/v2/qa/run_1001_clean.csv").read_text()
    ingest(client, api_key, "unitless.csv", csv, str(run_id))
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        workspace_id = run.workspace_id
        metrics = db.scalars(select(MeasurementType)).all()
        chosen = [metric for metric in metrics if metric.code in ("ph", "od_600")]
        metric_ids = {metric.code: metric.id for metric in chosen}
    if approved:
        register_unitless_plan(approved)
    principal = principal_factory(
        "admin", workspace_id=workspace_id, principal_type="user", display_name="Ada Admin"
    )
    app.dependency_overrides[require_auth] = lambda: principal
    app.dependency_overrides[get_authorization_context] = lambda: principal
    yield run_id, metric_ids, principal
    app.dependency_overrides.pop(require_auth, None)
    app.dependency_overrides.pop(get_authorization_context, None)


def test_unitless_confirmation_makes_only_reviewed_signal_visible(client, unitless):
    run_id, ids, _ = unitless
    data_url = f"/api/runs/{run_id}/data?series_representation=acquisition-v1"
    before = client.get(data_url)
    assert before.status_code == 200, before.text
    assert {row["variable_name"] for row in before.json()["eligibility_exclusions"]} == {
        "od_600",
        "ph",
    }
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    preview = client.get(url)
    assert preview.status_code == 200, preview.text
    assert preview.json()["observation_count"] == 2
    assert client.get(data_url).json()["variables"] == []
    with SessionLocal() as db:
        original = {
            row.id: (row.value_numeric, row.quality)
            for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
        }
    confirmed = client.post(
        url, json={"manifest_digest": preview.json()["manifest_digest"], "dimensionless": True}
    )
    assert confirmed.status_code == 200, confirmed.text
    after = client.get(data_url)
    assert after.status_code == 200, after.text
    assert {row["variable_name"] for row in after.json()["variables"]} == {"ph"}
    assert {row["variable_name"] for row in after.json()["eligibility_exclusions"]} == {"od_600"}
    assert int(after.json()["data_revision"]) == int(before.json()["data_revision"]) + 1
    with SessionLocal() as db:
        observations = db.scalars(select(Measurement).where(Measurement.run_id == run_id)).all()
        assert {row.id: (row.value_numeric, row.quality) for row in observations} == original
        assert sum(REVIEW_KEY in (row.measurement_metadata or {}) for row in observations) == 2
    repeated = client.post(
        url, json={"manifest_digest": preview.json()["manifest_digest"], "dimensionless": True}
    )
    assert repeated.status_code == 409
    assert repeated.json()["detail"] == {
        "code": "unitless_review_empty",
        "message": "No observations with missing units remain for this metric.",
    }


@pytest.mark.parametrize("consent", [None, False, "true", 1])
def test_unitless_review_requires_literal_consent(client, unitless, consent):
    run_id, ids, _ = unitless
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    body = {"manifest_digest": client.get(url).json()["manifest_digest"]}
    if consent is not None:
        body["dimensionless"] = consent
    assert client.post(url, json=body).status_code == 422
    with SessionLocal() as db:
        assert all(
            REVIEW_KEY not in (row.measurement_metadata or {})
            for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
        )


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("revision", "unitless_review_changed"),
        ("catalogue", "unitless_review_refused"),
        ("raw_generation", "unitless_evidence_unsupported"),
        ("active_ingestion", "unitless_review_refused"),
        ("digest", "unitless_review_changed"),
    ],
)
def test_changed_evidence_cannot_be_confirmed(client, unitless, change, code):
    run_id, ids, _ = unitless
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    digest = client.get(url).json()["manifest_digest"]
    with SessionLocal() as db:
        if change == "revision":
            db.get(Run, run_id).data_revision += 1
        elif change == "catalogue":
            db.get(MeasurementType, ids["ph"]).name = "Changed pH"
        elif change == "raw_generation":
            row = db.scalars(
                select(MeasurementNormalized).where(
                    MeasurementNormalized.measurement_type_id == ids["ph"]
                )
            ).first()
            row.norm_metadata = {**row.norm_metadata, "unit_assumption": "unsafe default"}
        elif change == "active_ingestion":
            source = db.scalars(select(DataSource).where(DataSource.run_id == run_id)).first()
            db.add(IngestionJob(id=uuid4(), data_source_id=source.id, status="pending"))
        else:
            digest = "0" * 64
        db.commit()
    response = client.post(url, json={"manifest_digest": digest, "dimensionless": True})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == code
    with SessionLocal() as db:
        assert all(
            REVIEW_KEY not in (row.measurement_metadata or {})
            for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
        )


@pytest.mark.parametrize("role", ["viewer", "technician", "scientist"])
def test_review_requires_workspace_admin(client, unitless, role):
    run_id, ids, principal = unitless
    principal.active_workspace.role = role
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    assert client.get(url).status_code == 403
    assert (
        client.post(url, json={"manifest_digest": "0" * 64, "dimensionless": True}).status_code
        == 403
    )


def test_foreign_run_is_hidden(client, unitless):
    run_id, ids, principal = unitless
    principal.active_workspace.id = uuid4()
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    response = client.get(url)
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"code": "not_found"}


@pytest.mark.parametrize("unitless", [{"sample": True}], indirect=True)
def test_first_run_sample_exposes_ph_and_od_only_after_explicit_review(client, unitless):
    run_id, ids, _ = unitless
    data_url = f"/api/runs/{run_id}/data?series_representation=acquisition-v1"
    before = client.get(data_url)
    assert before.status_code == 200, before.text
    assert len(before.json()["variables"]) == 15
    assert {row["variable_name"] for row in before.json()["eligibility_exclusions"]} == {
        "ph",
        "od_600",
    }
    for metric_id in ids.values():
        url = f"/api/runs/{run_id}/dimensionless-review/{metric_id}"
        preview = client.get(url)
        assert preview.status_code == 200, preview.text
        response = client.post(
            url, json={"manifest_digest": preview.json()["manifest_digest"], "dimensionless": True}
        )
        assert response.status_code == 200, response.text
    after = client.get(data_url)
    assert after.status_code == 200, after.text
    assert len(after.json()["variables"]) == 17
    assert after.json()["eligibility_exclusions"] == []


def _reviews(run_id):
    with SessionLocal() as db:
        return [
            row.measurement_metadata[REVIEW_KEY]
            for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
            if REVIEW_KEY in (row.measurement_metadata or {})
        ]


@pytest.mark.parametrize("unitless", [{"approved": ("ph",)}, {"approved": ()}], indirect=True)
def test_metric_without_catalogue_approval_is_not_offered_and_stays_withheld(
    client, unitless, request
):
    run_id, ids, _ = unitless
    approved = request.node.callspec.params["unitless"]["approved"]
    offered = client.get(f"/api/runs/{run_id}/dimensionless-review")
    assert offered.status_code == 200, offered.text
    assert set(offered.json()["metric_ids"]) == {str(ids[code]) for code in approved}
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['od_600']}"
    code = "metric_not_unitless" if approved else "scientific_catalogue_required"
    refused = client.get(url)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == code
    response = client.post(url, json={"manifest_digest": "0" * 64, "dimensionless": True})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == code
    data = client.get(f"/api/runs/{run_id}/data?series_representation=acquisition-v1").json()
    assert "od_600" in {row["variable_name"] for row in data["eligibility_exclusions"]}
    assert _reviews(run_id) == []


def test_confirmation_audit_names_the_admin_and_request(client, unitless):
    run_id, ids, principal = unitless
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    digest = client.get(url).json()["manifest_digest"]
    confirmed = client.post(url, json={"manifest_digest": digest, "dimensionless": True})
    assert confirmed.status_code == 200, confirmed.text
    with SessionLocal() as db:
        (audit,) = db.scalars(
            select(AuditLog).where(
                AuditLog.target_id == str(run_id),
                AuditLog.after_json["operation"].astext == "scientific_unit_readiness",
            )
        ).all()
    assert audit.actor == principal.display_name
    assert audit.request_id == confirmed.headers["X-Request-ID"]
    assert {review["actor"] for review in _reviews(run_id)} == {principal.display_name}


def test_preview_digest_is_64_lowercase_hex(client, unitless):
    run_id, ids, _ = unitless
    digest = client.get(f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}").json()[
        "manifest_digest"
    ]
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")


@pytest.mark.parametrize("digest", ["A" * 64, "a" * 63], ids=["uppercase", "63-chars"])
def test_confirmation_refuses_a_malformed_digest(client, unitless, digest):
    run_id, ids, _ = unitless
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    response = client.post(url, json={"manifest_digest": digest, "dimensionless": True})
    assert response.status_code == 422, response.text
    assert [error["loc"][-1] for error in response.json()["detail"]] == ["manifest_digest"]
    assert _reviews(run_id) == []


@pytest.mark.parametrize("stored", ["A" * 64, "a" * 63], ids=["uppercase", "63-chars"])
def test_stored_review_with_a_malformed_digest_is_not_eligible(client, unitless, stored):
    run_id, ids, _ = unitless
    data_url = f"/api/runs/{run_id}/data?series_representation=acquisition-v1"
    url = f"/api/runs/{run_id}/dimensionless-review/{ids['ph']}"
    preview = client.get(url).json()
    confirmed = client.post(
        url, json={"manifest_digest": preview["manifest_digest"], "dimensionless": True}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert {row["variable_name"] for row in client.get(data_url).json()["variables"]} == {"ph"}
    with SessionLocal() as db:
        for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id)):
            if REVIEW_KEY in (row.measurement_metadata or {}):
                review = {**row.measurement_metadata[REVIEW_KEY], "manifest_digest": stored}
                row.measurement_metadata = {**row.measurement_metadata, REVIEW_KEY: review}
        db.commit()
    data = client.get(data_url).json()
    assert data["variables"] == []
    assert {row["variable_name"] for row in data["eligibility_exclusions"]} == {"od_600", "ph"}
