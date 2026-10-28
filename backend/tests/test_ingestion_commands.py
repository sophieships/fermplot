"""Retry and reprocess through the API: what each answers and what each writes (#1359)."""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.api.endpoints import ingestion as ingestion_endpoint
from app.db.database import SessionLocal
from app.models.domain import DataSource, IngestionJob, ServicePrincipal, UploadedFile
from app.workers.ingestion import enqueue_reprocess_job
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    authorize_ingest_api_key,
    keyed,
    seed_failed_source,
)

pytestmark = pytest.mark.integration


def _authorize(monkeypatch, role: str) -> dict[str, str]:
    api_key = f"ingestion-{role}-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key, role=role)
    return {"X-Api-Key": api_key}


@pytest.fixture
def technician(requires_postgres, monkeypatch):
    return _authorize(monkeypatch, "technician")


def _jobs(source_id: UUID) -> list[tuple]:
    with SessionLocal() as db:
        return sorted(
            (str(job.id), job.status, job.current_step, job.job_attempt, job.completed_at)
            for job in db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id)
        )


def _queue_reprocess(source_id: UUID) -> UUID:
    with SessionLocal() as db:
        job = enqueue_reprocess_job(
            db, data_source_id=str(source_id), actor="queue", workspace_id=INGEST_WORKSPACE_ID
        )
        db.commit()
        return job.id


def _retry(client, headers, job_id):
    return client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(headers))


def _reprocess(client, headers, source_id):
    return client.post(f"/api/ingestions/{source_id}/reprocess", headers=keyed(headers))


def test_retry_through_the_api_resets_the_same_generation(client, technician):
    run_id, source_id, [job_id] = seed_failed_source("source_file_missing")

    response = _retry(client, technician, job_id)

    assert response.status_code == 202, response.text
    body = response.json()
    assert {key: body[key] for key in ("id", "status", "current_step", "completed_at")} == {
        "id": str(job_id),
        "status": "pending",
        "current_step": "operator_retry",
        "completed_at": None,
    }
    assert (body["run_id"], body["data_source_id"]) == (run_id, str(source_id))
    with SessionLocal() as db:
        job = db.get(IngestionJob, job_id)
        assert (job.job_attempt, job.error_detail, job.terminal_failure) == (0, None, False)
        assert db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).count() == 1


@pytest.mark.parametrize("state", ["assay_csv_invalid", "pending"])
def test_retry_of_a_non_retryable_or_pending_job_is_refused(client, technician, state):
    if state == "pending":
        _run_id, source_id, _ = seed_failed_source()
        job_id = _queue_reprocess(source_id)
    else:
        _run_id, source_id, [job_id] = seed_failed_source(state)
    before = _jobs(source_id)

    response = _retry(client, technician, job_id)

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": "ingestion_not_retryable",
        "job_id": str(job_id),
        "message": "This ingestion job cannot be retried",
    }
    assert _jobs(source_id) == before


def test_retry_while_a_sibling_is_active_names_it(client, technician):
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    active_id = _queue_reprocess(source_id)
    before = _jobs(source_id)

    response = _retry(client, technician, job_id)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["job_id"]) == ("ingestion_already_active", str(active_id))
    assert _jobs(source_id) == before


def test_reprocess_through_the_api_queues_without_opening_the_file(client, technician):
    run_id, source_id, _ = seed_failed_source()

    response = _reprocess(client, technician, source_id)

    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["status"], body["current_step"], body["run_id"]) == ("pending", "queued", run_id)
    with SessionLocal() as db:
        job = db.get(IngestionJob, UUID(body["id"]))
        assert job.data_source_id == source_id
        assert job.step_details["worker"]["kind"] == "reprocess"
        assert job.step_details["worker"]["workspace_id"] == str(INGEST_WORKSPACE_ID)
        assert job.actor == db.query(ServicePrincipal.name).scalar()
        uploaded = db.get(UploadedFile, db.get(DataSource, source_id).uploaded_file_id)
        assert not Path(uploaded.file_path).exists()


def test_reprocess_while_active_names_the_active_job(client, technician):
    _run_id, source_id, _ = seed_failed_source()
    active_id = _queue_reprocess(source_id)

    response = _reprocess(client, technician, source_id)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["job_id"]) == ("ingestion_already_active", str(active_id))
    assert [job[0] for job in _jobs(source_id)] == [str(active_id)]


def test_viewer_cannot_retry_or_reprocess(requires_postgres, client, monkeypatch):
    viewer = _authorize(monkeypatch, "viewer")
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    before = _jobs(source_id)

    for response in (_retry(client, viewer, job_id), _reprocess(client, viewer, source_id)):
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "workspace_permission_denied"
    assert _jobs(source_id) == before


@pytest.mark.parametrize("error_type", [RuntimeError, IntegrityError])
def test_reprocess_unexpected_failure_commits_nothing(
    technician, api_client, monkeypatch, error_type
):
    _run_id, source_id, _ = seed_failed_source()
    private_message = "private_constraint /srv/private.csv driver password parameter"
    error = (
        IntegrityError("INSERT private_table", {}, Exception(private_message))
        if error_type is IntegrityError
        else RuntimeError(private_message)
    )

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(ingestion_endpoint, "enqueue_reprocess_job", fail)
    client = api_client(lifespan=False, raise_server_exceptions=False)

    response = _reprocess(client, technician, source_id)

    assert response.status_code == 500
    assert "private_constraint" not in response.text
    assert _jobs(source_id) == []
