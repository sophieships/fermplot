"""A sample's volume: set at creation, filled once by an assay sheet, never changed (#134)."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import AuditLog, IngestionJob, Run, Sample
from app.services.ingestion_pipeline import AssayRowResolutionError
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
    run_ingestion_worker,
    upload,
)

pytestmark = pytest.mark.integration

SHEET = (
    "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\nS-1,8,{},glucose,4.2,g/L\n"
)


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _create(client, api_key, run_id, **fields) -> str:
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8, **fields},
        headers=keyed({"X-Api-Key": api_key}),
    )
    assert created.status_code == 201, created.text
    return created.json()["result"]["id"]


def _volume(client, api_key, sample_id: str) -> float | None:
    read = client.get(f"/api/samples/{sample_id}", headers={"X-Api-Key": api_key})
    assert read.status_code == 200, read.text
    return read.json()["volume_ml"]


def _revision(run_id: str) -> int:
    with SessionLocal() as db:
        return db.query(Run).filter(Run.id == UUID(run_id)).one().data_revision


def _refused_sheet(client, api_key, run_id: str, volume: str) -> tuple[str, str]:
    """Ingest a sheet that must be refused; return the job's error code and message."""
    accepted = upload(
        client, api_key, "second.csv", SHEET.format(volume), run_id, file_kind="assay"
    )
    assert accepted.status_code == 202, accepted.text
    with pytest.raises(AssayRowResolutionError):
        run_ingestion_worker()
    with SessionLocal() as db:
        job = db.query(IngestionJob).filter(IngestionJob.id == accepted.json()["job_id"]).one()
    assert job.status == "dead_letter"
    assert job.error_detail is not None and job.error_message is not None
    return job.error_detail["code"], job.error_message


def test_a_volume_set_at_creation_is_returned_and_a_different_one_is_refused(client, api_key):
    run_id = create_run("sample volume at creation")
    sample_id = _create(client, api_key, run_id, volume_ml=100)
    revision = _revision(run_id)

    assert _volume(client, api_key, sample_id) == 100.0
    code, message = _refused_sheet(client, api_key, run_id, "150")

    assert code == "assay_sample_metadata_conflict"
    assert "conflicting volume_ml" in message
    assert _volume(client, api_key, sample_id) == 100.0
    assert _revision(run_id) == revision


def test_a_sample_without_a_volume_accepts_one_once_with_an_audit_row(client, api_key):
    run_id = create_run("sample volume filled")
    sample_id = _create(client, api_key, run_id)
    revision = _revision(run_id)

    filled = ingest(client, api_key, "first.csv", SHEET.format("100"), run_id, file_kind="assay")

    assert filled["status"] == "completed"
    assert _volume(client, api_key, sample_id) == 100.0
    assert _revision(run_id) == revision + 1
    with SessionLocal() as db:
        (audit,) = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "sample", AuditLog.action == "update")
            .filter(AuditLog.target_id == sample_id)
            .all()
        )
    assert audit.before_json is not None and audit.after_json is not None
    assert (audit.before_json["volume_ml"], audit.after_json["volume_ml"]) == (None, 100.0)

    code, _ = _refused_sheet(client, api_key, run_id, "120")

    assert code == "assay_sample_metadata_conflict"
    assert _volume(client, api_key, sample_id) == 100.0
    assert _revision(run_id) == revision + 1


def test_an_assay_sheet_creates_its_sample_with_the_volume_it_carries(client, api_key):
    run_id = create_run("sample volume from a sheet")

    ingest(client, api_key, "sheet.csv", SHEET.format("75.5"), run_id, file_kind="assay")

    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == UUID(run_id)).one()
        assert sample.volume_ml == 75.5
