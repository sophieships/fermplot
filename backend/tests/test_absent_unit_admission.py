"""A blank unit adopts the metric's canonical unit only where the active plan says so."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementNormalized, MeasurementType, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests.unit_resolution_support import create_run, ingest, normalized_rows, prepare_ingest_env

pytestmark = [pytest.mark.integration, pytest.mark.core]


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        ph.is_reviewed = True
        db.commit()
    return api_key


def _activate(absent_unit: str) -> None:
    with SessionLocal() as db:
        metrics = db.scalars(select(MeasurementType)).all()
        ph = next(metric for metric in metrics if metric.code == "ph")
        plan = PilotCataloguePlan(
            schema_version=2,
            expected_catalogue_digest=catalogue_snapshot(
                metrics, db.scalars(select(Unit)).all(), db.scalars(select(UnitAlias)).all()
            )["catalogue_digest"],
            reviewer="Synthetic absent-unit fixture",
            reviewed_at=datetime.now(timezone.utc),
            metrics=[{
                "metric_id": ph.id, "canonical_unit_id": ph.default_unit_id,
                "absent_unit": absent_unit, "source_unit_ids": [ph.default_unit_id],
                "rationale": "pH is its own scale; a pH column has no other unit",
            }],
        )
        register_pilot_plan(db, plan=plan, operator="absent unit test", activate=True)
        db.commit()


def _read(client, api_key, run_id):
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
        headers={"X-Api-Key": api_key},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    values = {row["variable_name"]: row["values"] for row in data["variables"]}
    exclusions = [
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data["eligibility_exclusions"]
    ]
    return values, exclusions


def _unconfirmed_fuzzy(run_id: str, column: str) -> None:
    with SessionLocal() as db:
        for row in normalized_rows(run_id, column):
            normalized = db.get(MeasurementNormalized, row.id)
            evidence = {**normalized.norm_metadata["scientific_unit_evidence"],
                        "mapping_resolution_method": "fuzzy", "mapping_confirmed": False}
            normalized.norm_metadata = {**normalized.norm_metadata,
                                        "scientific_unit_evidence": evidence}
        db.commit()


def test_a_blank_ph_unit_with_an_exact_mapping_is_admitted_when_the_plan_adopts_ph(
    api_key, client
):
    run_id = create_run("blank-ph-adopted")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n1,6.9\n", run_id)
    assert _read(client, api_key, run_id) == ({}, [("ph", "reported_unit_missing", 2)])

    _activate("adopt_canonical")

    assert _read(client, api_key, run_id) == ({"ph": [6.8, 6.9]}, [])


def test_a_blank_ph_unit_from_an_unconfirmed_fuzzy_mapping_stays_unconfirmed(api_key, client):
    run_id = create_run("blank-ph-fuzzy")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n", run_id)
    _unconfirmed_fuzzy(run_id, "pH")

    _activate("adopt_canonical")

    assert _read(client, api_key, run_id) == ({}, [("ph", "mapping_unconfirmed", 1)])


def test_a_blank_unit_on_a_withhold_metric_stays_withheld(api_key, client):
    run_id = create_run("blank-ph-withheld")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n", run_id)

    _activate("withhold")

    assert _read(client, api_key, run_id) == ({}, [("ph", "reported_unit_missing", 1)])
