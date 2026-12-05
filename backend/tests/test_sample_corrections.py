"""Corrected sample and assay values stay effective across reads and source replay."""

import csv
import io
import zipfile
from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import Run, Sample
from app.services.ingestion_pipeline import AssayRowResolutionError
from app.services.reactor_inputs import sample_withdrawals
from tests.unit_resolution_support import (
    authorize_ingest_api_key,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
    run_ingestion_worker,
    upload,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}


def test_corrections_survive_source_reprocess_on_the_same_observations(client, headers):
    run_id = create_run("corrected imported sample")
    base = f"/api/runs/{run_id}"
    ingested = ingest(
        client,
        headers["X-Api-Key"],
        "assay.csv",
        "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n"
        "S-1,8,100,glucose,4200,mg/L\n",
        run_id,
        file_kind="assay",
    )
    assert ingested["status"] == "completed"
    (sample,) = client.get(f"{base}/samples", headers=headers).json()["samples"]
    (assay,) = client.get(f"{base}/assay-results", headers=headers).json()["assay_results"]
    sample_path = f"/api/samples/{sample['id']}/corrections"
    assay_path = f"/api/assay-results/{assay['id']}/corrections"
    with SessionLocal() as db:
        before = db.query(Run).filter_by(id=UUID(run_id)).one().data_revision

    key = keyed(headers)
    sample_body = {"sample_time_hours": 9, "volume_ml": 125, "reason": "Checked collection log"}
    corrected = client.post(sample_path, headers=key, json=sample_body)
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["result"]["data_revision"] == str(before + 1)
    replay = client.post(sample_path, headers=key, json=sample_body)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["receipt_id"] == corrected.json()["receipt_id"]

    for offset, value, reason in [(2, 5000, "Reviewed output"), (3, 5500, "Checked dilution")]:
        corrected = client.post(
            assay_path, headers=keyed(headers), json={"value_numeric": value, "reason": reason}
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["result"]["data_revision"] == str(before + offset)

    replayed_source = client.post(
        f"/api/ingestions/{ingested['data_source_id']}/reprocess", headers=keyed(headers)
    )
    assert replayed_source.status_code == 202, replayed_source.text
    run_ingestion_worker()

    (current,) = client.get(f"{base}/samples", headers=headers).json()["samples"]
    assert (current["id"], current["sample_time_hours"], current["volume_ml"]) == (
        sample["id"],
        9,
        125,
    )
    (current_assay,) = client.get(f"{base}/assay-results", headers=headers).json()["assay_results"]
    assert (
        current_assay["id"],
        current_assay["value_numeric"],
        current_assay["canonical_value_numeric"],
    ) == (assay["id"], 5500, 5.5)
    data = client.get(
        f"{base}/data",
        headers=headers,
        params={"metrics": ["glucose"], "series_representation": "acquisition-v1"},
    )
    assert data.status_code == 200, data.text
    (chart_assay,) = data.json()["assay_results"]
    (chart_sample,) = data.json()["samples"]
    assert chart_assay["canonical_value_numeric"] == 5.5
    assert chart_sample["sample_time_hours"] == 9

    exported = client.get(f"{base}/export?include=assays", headers=headers)
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        (row,) = csv.DictReader(io.StringIO(archive.read("assays.csv").decode()))
        assert (row["value"], row["reported_value"]) == ("5.5", "5500.0")

    (sample_edit,) = client.get(sample_path, headers=headers).json()
    assert (sample_edit["before"]["sample_time_hours"], sample_edit["before"]["volume_ml"]) == (
        8,
        100,
    )
    assert sample_edit["reason"] == "Checked collection log"
    assert sample_edit["data_revision"] == str(before + 1)
    assert sample_edit["actor"] and sample_edit["corrected_at"]
    edits = client.get(assay_path, headers=headers).json()
    assert [
        (edit["before"]["value_numeric"], edit["after"]["value_numeric"], edit["reason"])
        for edit in edits
    ] == [(4200, 5000, "Reviewed output"), (5000, 5500, "Checked dilution")]

    with SessionLocal() as db:
        assert db.query(Run).filter_by(id=UUID(run_id)).one().data_revision == before + 4
        samples = db.query(Sample).filter(Sample.run_id == run_id).all()
        assert sample_withdrawals(samples, has_sampled_volume=False).withdrawals == ((9, 0.125),)


def test_sample_correction_requires_a_scientist_and_valid_fields(client, headers, monkeypatch):
    run_id = create_run("sample correction validation")
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert created.status_code == 201, created.text
    path = f"/api/samples/{created.json()['result']['id']}/corrections"
    for body in (
        {"volume_ml": 10, "reason": "  "},
        {"volume_ml": 0, "reason": "Checked volume"},
        {"reason": "Missing correction"},
    ):
        response = client.post(path, headers=keyed(headers), json=body)
        assert response.status_code == 422, response.text

    technician = "correction-technician"
    authorize_ingest_api_key(monkeypatch, technician, role="technician")
    response = client.post(
        path,
        headers=keyed({"X-Api-Key": technician}),
        json={"volume_ml": 10, "reason": "Checked volume"},
    )
    assert response.status_code == 403, response.text
    assert client.get(path, headers={"X-Api-Key": technician}).json() == []
    with SessionLocal() as db:
        assert db.query(Run).filter_by(id=UUID(run_id)).one().data_revision == 1


def test_correcting_a_conflicting_sample_allows_the_failed_import_to_retry(client, headers):
    run_id = create_run("sample conflict correction")
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8, "volume_ml": 100},
        headers=keyed(headers),
    )
    assert created.status_code == 201, created.text
    sample_id = created.json()["result"]["id"]
    accepted = upload(
        client,
        headers["X-Api-Key"],
        "conflicting-assay.csv",
        "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n"
        "S-1,8,125,glucose,4.2,g/L\n",
        run_id,
        file_kind="assay",
    )
    assert accepted.status_code == 202, accepted.text
    job_path = f"/api/ingestions/{accepted.json()['job_id']}"
    with pytest.raises(AssayRowResolutionError):
        run_ingestion_worker()
    failure = client.get(job_path, headers=headers).json()
    assert failure["error_code"] == "assay_sample_metadata_conflict"
    assert "Correct sample" in failure["safe_error_message"]

    corrected = client.post(
        f"/api/samples/{sample_id}/corrections",
        json={"volume_ml": 120, "reason": "Measured actual withdrawal"},
        headers=keyed(headers),
    )
    assert corrected.status_code == 200, corrected.text
    retry = client.post(f"{job_path}/retry", headers=keyed(headers))
    assert retry.status_code == 202, retry.text
    run_ingestion_worker()
    assert client.get(job_path, headers=headers).json()["status"] == "completed"
    (sample,) = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    assert (sample["id"], sample["volume_ml"]) == (sample_id, 120)
