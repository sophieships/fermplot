"""Retry and reprocess through the API: what each answers and what each writes (#1359)."""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import UUID

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError

from app.api import ingestion_queue
from app.db.database import SessionLocal
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    DataSource,
    IngestionJob,
    Job,
    UploadedFile,
    User,
)
from app.services.initiating_authority import host_operator
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND, enqueue_reprocess_job
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    ingest_session,
    keyed,
    seed_failed_source,
    session_user,
)

pytestmark = pytest.mark.integration


def _authorize(monkeypatch, role: str) -> dict[str, str]:
    auth = ingest_session(role)
    return {"Authorization": auth}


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
            db,
            host_operator("tester", INGEST_WORKSPACE_ID),
            data_source_id=str(source_id),
            actor="queue",
        )
        db.commit()
        return job.id


def _receipts() -> list[tuple]:
    with SessionLocal() as db:
        return [
            (row.operation, row.status_code, row.result_kind, row.result_id)
            for row in db.query(CommandReceipt)
        ]


def _audits(job_id) -> list[tuple]:
    with SessionLocal() as db:
        return [
            (row.action, row.before_json, row.after_json)
            for row in db.query(AuditLog).filter(
                AuditLog.target_type == "ingestion_job", AuditLog.target_id == str(job_id)
            )
        ]


def _post(client, headers, write, target):
    kwargs = {"json": {"change_reason": "recalibration"}} if write == "reprocess" else {}
    return client.post(f"/api/ingestions/{target}/{write}", headers=headers, **kwargs)


def _retry(client, headers, job_id):
    return _post(client, keyed(headers), "retry", job_id)


def _reprocess(client, headers, source_id):
    return _post(client, keyed(headers), "reprocess", source_id)


def _seed_write(write: str) -> tuple[UUID, UUID]:
    """Seed one retryable failure; return the source and the id the write's path names."""
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    return source_id, job_id if write == "retry" else source_id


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
        job = db.get_one(IngestionJob, job_id)
        assert (job.job_attempt, job.error_detail) == (0, None)
        assert db.get_one(Job, job_id).state == "queued"
        assert db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).count() == 1
        receipt = db.query(CommandReceipt).one()
    assert _receipts() == [("ingestion.retry", 202, "ingestion_job", job_id)]
    assert response.headers["Command-Receipt-ID"] == str(receipt.id)
    assert "no-store" in response.headers["Cache-Control"]
    assert _audits(job_id) == [
        (
            "update",
            {"status": "dead_letter", "current_step": "intake", "job_attempt": 0},
            {"status": "pending", "current_step": "operator_retry", "job_attempt": 0},
        )
    ]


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
        job = db.get_one(IngestionJob, UUID(body["id"]))
        assert job.data_source_id == source_id
        assert job.step_details["worker"]["kind"] == "reprocess"
        assert job.step_details["worker"]["workspace_id"] == str(INGEST_WORKSPACE_ID)
        assert job.actor == db.scalar(
            select(User.display_name).where(User.id == session_user(technician["Authorization"]))
        )
        uploaded = db.get_one(UploadedFile, db.get_one(DataSource, source_id).uploaded_file_id)
        assert not Path(uploaded.file_path).exists()
    assert _receipts() == [("ingestion.reprocess", 202, "ingestion_job", job.id)]
    assert "Command-Receipt-ID" in response.headers
    assert [action for action, _before, _after in _audits(job.id)] == ["create"]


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

    monkeypatch.setattr("app.workers.ingestion.enqueue_reprocess_job", fail)
    client = api_client(lifespan=False, raise_server_exceptions=False)

    response = _reprocess(client, technician, source_id)

    assert response.status_code == 500
    assert "private_constraint" not in response.text
    assert _jobs(source_id) == []
    assert _receipts() == []


def test_a_reprocess_without_a_key_is_refused_and_queues_nothing(client, technician):
    source_id, target = _seed_write("reprocess")
    before = _jobs(source_id)

    response = _post(client, technician, "reprocess", target)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }
    assert _jobs(source_id) == before
    assert _receipts() == []


def test_a_retry_without_a_key_resets_the_job_under_its_own_receipt(client, technician):
    source_id, job_id = _seed_write("retry")

    response = _post(client, technician, "retry", job_id)

    assert response.status_code == 202, response.text
    assert "Command-Replayed" not in response.headers
    assert _receipts() == [("ingestion.retry", 202, "ingestion_job", job_id)]
    assert [job[1:3] for job in _jobs(source_id)] == [("pending", "operator_retry")]
    assert len(_audits(job_id)) == 1


@pytest.mark.parametrize("write", ["retry", "reprocess"])
def test_a_repeated_write_replays_its_receipt_with_the_job_as_it_now_stands(
    client, technician, write
):
    source_id, target = _seed_write(write)
    headers = keyed(technician)
    first = _post(client, headers, write, target)
    assert first.status_code == 202, first.text
    with SessionLocal() as db:
        db.get_one(IngestionJob, UUID(first.json()["id"])).current_step = "intake"
        db.commit()

    again = _post(client, headers, write, target)

    assert again.status_code == 202, again.text
    assert again.headers["Command-Replayed"] == "true"
    assert again.headers["Command-Receipt-ID"] == first.headers["Command-Receipt-ID"]
    assert again.json() == {**first.json(), "current_step": "intake"}
    assert len(_receipts()) == 1
    assert len(_jobs(source_id)) == 1 + (write == "reprocess")
    assert len(_audits(first.json()["id"])) == 1


def _await_advisory_waiter() -> None:
    deadline = time.monotonic() + 4
    with SessionLocal() as db:
        while time.monotonic() < deadline:
            waiting = db.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    " AND database = (SELECT oid FROM pg_database"
                    " WHERE datname = current_database())"
                )
            ).scalar()
            db.rollback()
            if waiting:
                return
            time.sleep(0.02)
    raise AssertionError("the duplicate never waited on the command lock")


@pytest.mark.parametrize("write", ["retry", "reprocess"])
def test_concurrent_duplicate_write_replays_the_original_receipt(
    client, technician, monkeypatch, write
):
    source_id, target = _seed_write(write)
    headers = keyed(technician)
    inside = Event()
    original = ingestion_queue.active_ingestion_job

    def hold_until_the_duplicate_waits(*args, **kwargs):
        if not inside.is_set():
            inside.set()
            _await_advisory_waiter()
        return original(*args, **kwargs)

    monkeypatch.setattr(ingestion_queue, "active_ingestion_job", hold_until_the_duplicate_waits)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending_first = pool.submit(_post, client, headers, write, target)
        assert inside.wait(10)
        pending_duplicate = pool.submit(_post, client, headers, write, target)
        first, duplicate = pending_first.result(), pending_duplicate.result()

    assert (first.status_code, duplicate.status_code) == (202, 202), duplicate.text
    assert "Command-Replayed" not in first.headers
    assert duplicate.headers["Command-Replayed"] == "true"
    assert duplicate.json()["id"] == first.json()["id"]
    assert len(_receipts()) == 1
    assert len(_jobs(source_id)) == 1 + (write == "reprocess")


def test_a_second_technician_cannot_reset_a_claimed_retry(requires_postgres, client, monkeypatch):
    first = _authorize(monkeypatch, "technician")
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    assert _retry(client, first, job_id).status_code == 202
    with SessionLocal() as db:
        claim = job_queue.claim(db, INGESTION_KIND, owner="first-worker")
        db.commit()
    assert claim is not None and claim.job_id == job_id
    with SessionLocal() as db:
        claimed, queue = db.get_one(IngestionJob, job_id), db.get_one(Job, job_id)
        lease = (claimed.live_status, claimed.job_attempt, queue.lease_owner, queue.lease_token)
    second = _authorize(monkeypatch, "technician")

    response = _retry(client, second, job_id)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "ingestion_not_retryable"
    with SessionLocal() as db:
        job, queue = db.get_one(IngestionJob, job_id), db.get_one(Job, job_id)
        assert (job.live_status, job.job_attempt, queue.lease_owner, queue.lease_token) == lease
    assert lease[0] == "running"
    assert len(_receipts()) == 1


def test_a_claimed_generation_reads_and_filters_as_running(requires_postgres, client, monkeypatch):
    technician = _authorize(monkeypatch, "technician")
    _run_id, _source_id, [job_id] = seed_failed_source("source_file_missing")
    assert _retry(client, technician, job_id).status_code == 202

    def listed(status: str) -> list[tuple[str, str]]:
        response = client.get(f"/api/ingestions?status={status}", headers=technician)
        assert response.status_code == 200, response.text
        return [(job["id"], job["status"]) for job in response.json()["jobs"]]

    assert listed("pending") == [(str(job_id), "pending")]
    assert listed("running") == []
    with SessionLocal() as db:
        claim = job_queue.claim(db, INGESTION_KIND, owner="first-worker")
        db.commit()
    assert claim is not None and claim.job_id == job_id

    assert listed("running") == [(str(job_id), "running")]
    assert listed("pending") == []
    detail = client.get(f"/api/ingestions/{job_id}", headers=technician)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "running"
    with SessionLocal() as db:
        assert (
            db.scalar(text("SELECT status FROM ingestion_jobs WHERE id = :id"), {"id": job_id})
            == "pending"
        )


@pytest.mark.parametrize("write", ["retry", "reprocess"])
def test_receipt_failure_rolls_back_ingestion_write(technician, api_client, write):
    source_id, target = _seed_write(write)
    before = _jobs(source_id)

    def fail(mapper, connection, receipt):
        raise RuntimeError("receipt publication failed")

    client = api_client(lifespan=False, raise_server_exceptions=False)
    event.listen(CommandReceipt, "before_insert", fail)
    try:
        response = _post(client, keyed(technician), write, target)
    finally:
        event.remove(CommandReceipt, "before_insert", fail)

    assert response.status_code == 500
    assert _jobs(source_id) == before
    assert _receipts() == []
    with SessionLocal() as db:
        assert db.query(AuditLog).filter(AuditLog.target_type == "ingestion_job").count() == 0


@pytest.mark.parametrize("write", ["retry", "reprocess"])
def test_ingestion_write_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    client, technician, monkeypatch, write
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "200")
    source_id, target = _seed_write(write)
    table = "ingestion_jobs" if write == "retry" else "data_sources"
    before = _jobs(source_id)
    blocker = SessionLocal()
    blocker.execute(text(f"SELECT 1 FROM {table} WHERE id = :id FOR UPDATE"), {"id": target})
    try:
        response = _post(client, keyed(technician), write, target)
    finally:
        blocker.rollback()
        blocker.close()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "command_busy"
    assert response.headers["Retry-After"] == "1"
    assert _jobs(source_id) == before
    assert _receipts() == []


def test_a_pending_generation_keeps_its_active_job(technician):
    _, source_id, _ = seed_failed_source("source_file_missing")
    job_id = _queue_reprocess(source_id)
    with pytest.raises(IntegrityError, match="pending"), SessionLocal.begin() as db:
        db.execute(text("DELETE FROM jobs WHERE id = :id"), {"id": job_id})
    with SessionLocal() as db:
        db.execute(text("DELETE FROM ingestion_jobs WHERE id = :id"), {"id": job_id})
        db.commit()
        assert db.get(Job, job_id) is None


def test_a_live_ingestion_job_cannot_be_superseded_in_sql(technician):
    _, source_id, _ = seed_failed_source("source_file_missing")
    job_id = _queue_reprocess(source_id)
    with pytest.raises(IntegrityError, match="ingestion"), SessionLocal.begin() as db:
        db.execute(
            text(
                "UPDATE ingestion_jobs SET status = 'superseded', completed_at = now() WHERE id = :id"
            ),
            {"id": job_id},
        )


def test_completed_uploads_do_not_reopen(technician):
    _, source_id, _ = seed_failed_source("source_file_missing")
    with SessionLocal.begin() as db:
        source = db.get_one(DataSource, source_id)
        upload_id = source.uploaded_file_id
        db.execute(
            text("UPDATE uploaded_files SET status = 'completed' WHERE id = :id"), {"id": upload_id}
        )
    with pytest.raises(IntegrityError, match="cannot move"), SessionLocal.begin() as db:
        db.execute(
            text("UPDATE uploaded_files SET status = 'processing' WHERE id = :id"),
            {"id": upload_id},
        )
