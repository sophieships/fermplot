"""Admission of a measurement requires an exact metric match or a confirmed mapping."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementNormalized, MeasurementType
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import measurement_ineligibility_reason
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    mapping_for,
    normalized_rows,
    prepare_ingest_env,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

FUZZY_HEADER = "Glucosee (mg/L)"


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _exclusions(client, api_key, run_id):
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


def _reasons(run_id):
    with SessionLocal() as db:
        reason = measurement_ineligibility_reason(
            Measurement, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db)
        )
        return db.scalars(
            select(reason)
            .select_from(Measurement)
            .outerjoin(
                MeasurementNormalized,
                MeasurementNormalized.id == Measurement.normalized_measurement_id,
            )
            .where(Measurement.run_id == run_id)
            .order_by(Measurement.id)
        ).all()


def _reprocess(client, api_key, data_source_id):
    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess", headers=keyed({"X-Api-Key": api_key})
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def test_an_exact_match_is_admitted_without_confirmation(api_key, client):
    run_id = create_run("exact-mapping")
    ingest(client, api_key, "exact.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)

    mapping = mapping_for(run_id, "Glucose (mg/L)")
    assert (mapping.resolution_method, mapping.is_confirmed) == ("exact", False)
    evidence = normalized_rows(run_id, "Glucose (mg/L)")[0].norm_metadata[
        "scientific_unit_evidence"
    ]
    assert (evidence["mapping_resolution_method"], evidence["mapping_confirmed"]) == (
        "exact",
        False,
    )
    assert _exclusions(client, api_key, run_id) == ({"glucose": [1.0]}, [])


def test_a_fuzzy_match_waits_for_confirmation_and_a_reprocess(api_key, client):
    run_id = create_run("fuzzy-mapping")
    detail = ingest(client, api_key, "fuzzy.csv", f"Time (h),{FUZZY_HEADER}\n0,1000\n", run_id)
    assert detail["status"] == "completed", detail

    mapping = mapping_for(run_id, FUZZY_HEADER)
    with SessionLocal() as db:
        assert db.get(MeasurementType, mapping.measurement_type_id).code == "glucose"
    assert (mapping.resolution_method, mapping.is_confirmed) == ("fuzzy", False)
    assert _exclusions(client, api_key, run_id) == ({}, [("glucose", "mapping_unconfirmed", 1)])

    confirmed = client.post(
        f"/api/metric-mappings/{mapping.id}/confirm",
        json=None,
        headers=keyed({"X-Api-Key": api_key}),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert _exclusions(client, api_key, run_id) == ({}, [("glucose", "mapping_unconfirmed", 1)])

    _reprocess(client, api_key, detail["data_source_id"])
    assert _exclusions(client, api_key, run_id) == ({"glucose": [1.0]}, [])


@pytest.mark.parametrize(("confirmed", "expected"), [(False, "mapping_unconfirmed"), (True, None)])
def test_evidence_without_a_resolution_method_proves_no_exact_match(
    api_key, client, confirmed, expected
):
    run_id = create_run("evidence-before-resolution-method")
    ingest(client, api_key, "old.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        normalized = db.get(MeasurementNormalized, normalized_rows(run_id, "Glucose (mg/L)")[0].id)
        evidence = dict(normalized.norm_metadata["scientific_unit_evidence"])
        del evidence["mapping_resolution_method"]
        evidence["mapping_confirmed"] = confirmed
        normalized.norm_metadata = {
            **normalized.norm_metadata,
            "scientific_unit_evidence": evidence,
        }
        db.commit()

    assert _reasons(run_id) == [expected]
