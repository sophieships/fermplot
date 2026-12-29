"""Supersede, operator retry and the upload follow the ingestion job's declared moves (#1753)."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import (
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    TargetType,
    UploadedFile,
)
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
    seed_failed_source,
)

pytestmark = pytest.mark.integration

CSV = "Time (h),pH\n0,6.8\n1,6.9\n"
FAILURE = {
    "failure_kind": "permanent",
    "error_message": "Source file not found",
    "error_detail": {"code": "source_file_missing", "step": "intake"},
}


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _sibling(first_job_id: UUID, status: str, **fields) -> UUID:
    with SessionLocal() as db:
        first = db.get_one(IngestionJob, first_job_id)
        sibling = IngestionJob(
            id=uuid4(),
            data_source_id=first.data_source_id,
            status=status,
            step_details={"worker": dict(first.step_details["worker"])},
            completed_at=datetime.now(timezone.utc),
            **fields,
        )
        db.add(sibling)
        db.commit()
        return sibling.id


def _run_worker() -> None:
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def _job(job_id: UUID) -> IngestionJob:
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, job_id)
        db.expunge(job)
        return job


def _supersede_audits(job_id: UUID) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(
                AuditLog.target_type == TargetType.INGESTION_JOB,
                AuditLog.target_id == str(job_id),
                AuditLog.after_json["status"].astext == "superseded",
            )
            .all()
        )


def test_a_new_generation_supersedes_only_terminal_jobs_and_clears_their_failure(auth, client):
    run_id = create_run("supersede")
    first = UUID(ingest(client, auth, "ph.csv", CSV, run_id)["id"])
    dead = _sibling(first, "dead_letter", current_step="intake", **FAILURE)
    superseded = _sibling(first, "superseded", current_step="deduplicated")
    untouched = _job(superseded).updated_at

    source_id = _job(first).data_source_id
    response = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    _run_worker()

    assert _job(UUID(response.json()["id"])).status == "completed"
    for job_id in (first, dead):
        job = _job(job_id)
        assert (job.status, job.failure_kind) == ("superseded", None)
        assert (job.error_message, job.error_detail) == (None, None)
    for job_id, before in (
        (first, ("completed", None)),
        (dead, ("dead_letter", FAILURE["error_message"])),
    ):
        [audit] = _supersede_audits(job_id)
        assert (audit.before_json["status"], audit.before_json["error_message"]) == before
        assert audit.after_json == audit.before_json | {
            "status": "superseded",
            "error_message": None,
        }
    assert _supersede_audits(superseded) == []
    kept = _job(superseded)
    assert (kept.status, kept.current_step, kept.updated_at) == (
        "superseded",
        "deduplicated",
        untouched,
    )


def test_an_operator_retry_of_a_dead_letter_runs_beside_a_completed_generation(auth, client):
    run_id = create_run("retry beside completed")
    first = UUID(ingest(client, auth, "ph.csv", CSV, run_id)["id"])
    dead = _sibling(first, "dead_letter", current_step="intake", **FAILURE)

    response = client.post(f"/api/ingestions/{dead}/retry", headers=keyed({"Authorization": auth}))
    assert response.status_code == 202, response.text
    _run_worker()

    assert _job(dead).status == "completed"
    assert _job(first).status == "superseded"
    with SessionLocal() as db:
        generations = (
            db.query(MeasurementChannel.ingestion_job_id, MeasurementChannel.point_count)
            .filter(MeasurementChannel.run_id == run_id)
            .all()
        )
    assert generations == [(dead, 2)]


def test_an_operator_retry_returns_a_failed_upload_to_processing(auth, client):
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    with SessionLocal() as db:
        upload_id = db.get_one(DataSource, source_id).uploaded_file_id
        db.get_one(UploadedFile, upload_id).upload_metadata = {
            "ingestion_error": "gone",
            "ingestion_error_code": "source_file_missing",
        }
        db.commit()

    response = client.post(
        f"/api/ingestions/{job_id}/retry", headers=keyed({"Authorization": auth})
    )

    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        upload = db.get_one(UploadedFile, upload_id)
        assert (upload.status, upload.upload_metadata) == ("processing", {})
