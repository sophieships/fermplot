"""Assay unit dimensions and canonical values through the real write paths (#637)."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import AssayResult, IngestionJob, Sample
from app.services.ingestion_pipeline import AssayRowResolutionError
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    prepare_ingest_env,
    upload,
)


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


@pytest.mark.integration
def test_assay_csv_stores_the_canonical_value_exactly(ingest_env, client):
    run_id = create_run("assay-canonical-run")
    ingest(
        client,
        ingest_env,
        "assay-canonical.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,1000,mg/L\n",
        run_id,
        file_kind="assay",
    )

    results = client.get(
        f"/api/runs/{run_id}/assay-results",
        headers={"X-Api-Key": ingest_env},
    ).json()["assay_results"]
    assert len(results) == 1
    assert results[0]["value_numeric"] == 1000.0
    assert results[0]["unit_symbol"] == "mg/L"
    assert results[0]["canonical_value_numeric"] == 1.0
    assert results[0]["canonical_unit_symbol"] == "g/L"

    with SessionLocal() as db:
        stored = db.query(AssayResult).filter(AssayResult.run_id == run_id).one()
        assert stored.canonical_value_numeric == 1.0

@pytest.mark.integration
def test_assay_csv_with_a_wrong_dimension_unit_writes_nothing(ingest_env, client):
    run_id = create_run("assay-incompatible-run")
    response = upload(
        client,
        ingest_env,
        "assay-incompatible.csv",
        (
            "sample_code,sample_time_hours,analyte,value,unit\n"
            "S-1,8,glucose,4.2,g/L\n"
            "S-2,24,glucose,150,RPM\n"
        ),
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="not convertible"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(
        f"/api/ingestions/{job_id}",
        headers={"X-Api-Key": ingest_env},
    ).json()
    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "assay_unit_incompatible"
    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).one()
        assert job.error_detail["analyte"] == "glucose"
        assert job.error_detail["unit"] == "RPM"
        assert job.error_detail["canonical_unit"] == "g/L"
        assert job.error_detail["row"] == 3

@pytest.mark.integration
def test_manual_assay_result_refuses_a_wrong_dimension_unit(ingest_env, client):
    run_id = create_run("manual-assay-run")
    headers = {"X-Api-Key": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=headers,
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["id"]

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": "RPM",
            "value_numeric": 150,
        },
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "assay_unit_incompatible"
    assert refused.json()["detail"]["canonical_unit"] == "g/L"

    accepted = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": "mg/L",
            "value_numeric": 1000,
        },
        headers=headers,
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["canonical_value_numeric"] == 1.0
    assert accepted.json()["canonical_unit_symbol"] == "g/L"
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 1
