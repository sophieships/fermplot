"""A plain upload queues its durable resources and answers duplicates from current state."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.core.request_logging import RequestIdFilter, configured_formatter
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import (
    AuditAction,
    DataSource,
    IngestionJob,
    Job,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    Run,
    TargetType,
    UploadedFile,
    WorkspaceMembership,
)
from app.services import upload_storage
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND, IngestionWorker, ingestion_loop
from tests.channel_rules_fixtures import apply
from tests.database_synchronization import wait_for_blocked_session, wait_for_lock_waiters
from tests.layout_profile_fixtures import document, timestamp, value
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    NAIVE_CSV,
    PLAIN_CSV,
    QUEUE_MODELS,
    _approved_revision,
    _ingest,
    _job,
    _new_run,
    _plain_upload,
    _reservation_states,
    _row_counts,
    _staged,
    _stored_files,
    _upload_audits,
    _upload_capacity,
    metric_rule,
)
from tests.upload_fixtures import (
    uploads as uploads,
)

pytestmark = pytest.mark.integration


def _assert_queued(engine, tmp_path, response, *, filename, worker_kind):
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["is_duplicate"] is False
    assert payload["file_id"] == payload["data_source_id"]
    assert payload["interpretation"]["timezone"] == "UTC"
    with Session(engine) as db:
        assert db.get_one(UploadedFile, UUID(payload["file_id"])).status == "processing"
        assert db.get_one(Run, UUID(payload["run_id"])).status == "draft"
        assert db.get_one(DataSource, UUID(payload["data_source_id"])).run_id == UUID(
            payload["run_id"]
        )
        job = db.get_one(IngestionJob, UUID(payload["job_id"]))
        assert job.status == "pending"
        assert job.step_details["worker"]["kind"] == worker_kind
    assert _upload_audits(engine) == sorted(
        [
            (AuditAction.CREATE, TargetType.RUN, payload["run_id"]),
            (AuditAction.CREATE, TargetType.UPLOAD, payload["file_id"]),
        ]
    )
    assert _stored_files(tmp_path) == [
        payload["data_source_id"],
        f"{payload['data_source_id']}/{filename}",
    ]


def _attached(client, run_id, content=PLAIN_CSV, **data):
    response = _plain_upload(client, content=content, run_id=run_id, **data)
    assert response.status_code == 202, response.text
    return response.json()


def test_new_upload_queues_durable_resources(uploads, tmp_path):
    client, engine, _ = uploads
    response = _plain_upload(client, filename="queued.csv")
    _assert_queued(engine, tmp_path, response, filename="queued.csv", worker_kind="ingest")
    assert response.json()["interpretation"]["kind"] == "timeseries"


@pytest.mark.core
def test_plain_upload_worker_refuses_publication_after_the_uploader_loses_membership(uploads):
    client, engine, actor = uploads
    queued = _plain_upload(client)
    assert queued.status_code == 202, queued.text
    payload = queued.json()
    job_id = UUID(payload["job_id"])
    with Session(engine) as db, db.begin():
        db.get_one(
            WorkspaceMembership, membership_id(actor.id, DEVELOPMENT_SANDBOX_ID)
        ).is_active = False

    loop = ingestion_loop(engine)
    assert loop.run_once()
    assert not loop.run_once()

    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (job.state, job.error_code) == ("failed", "authority_revoked")
        generation = db.get_one(IngestionJob, job_id)
        assert generation.status == "dead_letter"
        assert db.get_one(UploadedFile, UUID(payload["file_id"])).status == "failed"
        run = db.get_one(Run, UUID(payload["run_id"]))
        assert (run.status, run.data_revision) == ("draft", 0)
        for model in (MeasurementRaw, MeasurementNormalized, Measurement):
            assert db.query(model).count() == 0


def test_assay_upload_queues_an_assay_job(uploads, tmp_path):
    client, engine, _ = uploads
    response = _plain_upload(
        client, content=b"sample_code,value\nS-1,4.2\n", filename="assay.csv", file_kind="assay"
    )
    _assert_queued(engine, tmp_path, response, filename="assay.csv", worker_kind="assay")
    assert response.json()["interpretation"]["kind"] == "assay"


def test_worker_logs_keep_the_id_of_the_request_that_queued_the_upload(
    uploads, monkeypatch, caplog
):
    client, engine, _ = uploads
    response = _plain_upload(client, content=b"not,a,valid,timeseries\n", filename="malformed.csv")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"
    job_id = response.json()["job_id"]

    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setattr(caplog.handler, "filters", [*caplog.handler.filters, RequestIdFilter()])
    formatter = configured_formatter("%(message)s")
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert ingestion_loop(engine).run_once()
        logging.getLogger("app.workers").info("Worker idle")

    worker_lines = [
        json.loads(formatter.format(record))
        for record in caplog.records
        if record.name.startswith("app.workers")
    ]
    assert any(f"Ingestion job {job_id} failed" in line["message"] for line in worker_lines)
    assert {line["request_id"] for line in worker_lines[:-1]} == {response.headers["X-Request-ID"]}
    assert worker_lines[-1]["message"] == "Worker idle"
    assert worker_lines[-1]["request_id"] == ""


def test_active_duplicate_answers_202_with_the_same_job(uploads):
    client, engine, _ = uploads
    run_id = _new_run(engine)
    first = _attached(client, run_id)
    with Session(engine) as db:
        db.get_one(Run, UUID(run_id)).timezone = None
        claim = job_queue.claim(db, INGESTION_KIND, owner="upload-test")
        db.commit()
    assert claim is not None and str(claim.job_id) == first["job_id"]

    duplicate = _plain_upload(client, run_id=run_id)

    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["job_id"] == first["job_id"]
    assert duplicate.json()["status"] == "running"
    assert duplicate.json()["is_duplicate"] is True
    assert _row_counts(engine, (IngestionJob,)) == {"IngestionJob": 1}
    with Session(engine) as db:
        assert db.get_one(Run, UUID(run_id)).timezone == "UTC"


def test_forced_duplicate_reuses_the_active_generation(uploads):
    client, engine, _ = uploads
    run_id = _new_run(engine)
    first = _attached(client, run_id)

    forced = _plain_upload(client, run_id=run_id, force_reprocess="true")

    assert forced.status_code == 202, forced.text
    assert forced.json()["job_id"] == first["job_id"]
    assert forced.json()["is_duplicate"] is True
    assert _job(engine, first["job_id"]).status == "pending"
    assert _row_counts(engine, (IngestionJob,)) == {"IngestionJob": 1}


def test_queue_failure_is_500_with_a_correlation_id_and_leaves_nothing(
    uploads, monkeypatch, tmp_path, caplog
):
    client, engine, _ = uploads
    before = _row_counts(engine)
    private = "private_constraint /srv/private.csv driver password parameter"

    def fail_queue(*args, **kwargs):
        raise RuntimeError(private)

    monkeypatch.setattr(upload, "enqueue_ingestion_job", fail_queue)
    response = _plain_upload(client, filename="failed.csv")

    assert response.status_code == 500, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ingestion_queue_creation_failed"
    assert private not in response.text
    assert private in caplog.text
    assert detail["correlation_id"] in caplog.text
    assert _row_counts(engine) == before
    assert _upload_audits(engine) == []
    assert _stored_files(tmp_path) == []


def _sized_csv(size):
    header = b"Time (h),OD 600\n"
    rows = b"".join(b"%d,0.1\n" % hour for hour in range(size))
    return (header + rows)[:size]


@pytest.mark.parametrize("excess", [0, 1])
def test_upload_at_the_size_ceiling_queues(uploads, monkeypatch, tmp_path, excess):
    client, engine, _ = uploads
    ceiling = 4096
    monkeypatch.setattr(upload_storage, "MAX_FILE_SIZE", ceiling)
    before = _row_counts(engine)

    response = _plain_upload(client, content=_sized_csv(ceiling + excess))

    if excess:
        assert response.status_code == 413, response.text
        assert response.json()["detail"] == {"code": "upload_too_large"}
        assert _row_counts(engine) == before
        assert _stored_files(tmp_path) == []
    else:
        assert response.status_code == 202, response.text
        with Session(engine) as db:
            assert db.get_one(UploadedFile, UUID(response.json()["file_id"])).file_size == ceiling


def test_concurrent_identical_attaches_create_one_source(uploads):
    client, engine, _ = uploads
    run_id = _new_run(engine)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: _plain_upload(client, run_id=run_id), range(2)))

    answers = sorted(
        (response.status_code, response.json()["is_duplicate"]) for response in responses
    )
    assert answers in ([(200, True), (202, False)], [(202, False), (202, True)]), answers
    assert len({response.json()["data_source_id"] for response in responses}) == 1
    with Session(engine) as db:
        assert db.query(DataSource).filter_by(run_id=UUID(run_id)).count() == 1


def test_reinterpretation_conflict_refuses_before_any_write(uploads, tmp_path):
    client, engine, _ = uploads
    _upload_capacity(engine, tmp_path)
    run_id = _new_run(engine)
    first = _attached(client, run_id, content=NAIVE_CSV)
    before, files = _row_counts(engine), _stored_files(tmp_path)

    refused = _plain_upload(client, content=NAIVE_CSV, run_id=run_id, timezone="America/Chicago")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "source_interpretation_conflict"
    assert refused.json()["detail"]["data_source_id"] == first["data_source_id"]
    assert _row_counts(engine) == before
    assert _stored_files(tmp_path) == files
    assert _reservation_states(engine) == ["published", "abandoned"]


def _failed_pacific_upload(client, engine):
    run_id = _new_run(engine)
    content = NAIVE_CSV.replace(b"OD 600", b"Zzyzx Flux (zz)")
    pacific = _attached(client, run_id, content=content, timezone="America/Los_Angeles")
    with Session(engine) as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        job = worker.run_once()
        assert job is not None and job.id == UUID(pacific["job_id"])
    first = client.get(f"/api/ingestions/{pacific['job_id']}")
    assert first.status_code == 200, first.text
    failed = first.json()
    assert failed["status"] in ("failed", "dead_letter")
    assert failed["retry_allowed"] is True
    assert failed["error_code"] == "no_columns_matched_metric_catalog"
    return run_id, content, failed


def _failed_profile_uploads(client, engine, tmp_path):
    _upload_capacity(engine, tmp_path)
    unbound_channel = "Zzyzx Flux (mg/L)"
    columns = ["Timestamp", "OD 600", unbound_channel]
    header = ",".join(columns)
    example = f"{header}\n2025-01-15T08:00:00,0.1,\n".encode()
    content = f"{header}\n2025-01-15T08:00:00,,0.1\n".encode()
    layout = document(columns, [timestamp(), value(), value()])
    staged_example = _staged(client, {}, "example.csv", example)
    profile_id, first = _approved_revision(client, {}, staged_example, layout)
    run_id = _new_run(engine)
    failed = []
    for zone in ("America/Los_Angeles", "UTC"):
        uploaded = _attached(
            client, run_id, content=content, timezone=zone, source_profile_revision_id=first
        )
        _ingest()
        job = client.get(f"/api/ingestions/{uploaded['job_id']}")
        assert job.status_code == 200, job.text
        outcome = job.json()
        assert (outcome["status"], outcome["error_code"]) == (
            "dead_letter",
            "no_columns_matched_metric_catalog",
        )
        failed.append(outcome)
    staged_id = _staged(client, {}, "reader.csv", content)
    _, newer = _approved_revision(
        client,
        {},
        staged_id,
        layout,
        profile_id=profile_id,
        channels={unbound_channel: metric_rule("glucose", "mg/L")},
    )
    pacific, utc = failed
    return run_id, pacific, utc, newer


def _reactivate(client, run_id, content, failed, operation):
    if operation == "forced-upload":
        return _plain_upload(
            client,
            run_id=run_id,
            content=content,
            timezone="America/Los_Angeles",
            force_reprocess="true",
        )
    target = failed["id"] if operation == "retry" else failed["data_source_id"]
    return client.post(f"/api/ingestions/{target}/{operation}", headers=keyed({}))


def _assert_only_active_job(engine, run_id, job_id, source_id):
    with Session(engine) as db:
        jobs = db.execute(
            select(IngestionJob.id, IngestionJob.data_source_id)
            .join(DataSource)
            .where(
                DataSource.run_id == UUID(run_id),
                IngestionJob.live_status.in_(("pending", "running")),
            )
        ).all()
        assert jobs == [(UUID(job_id), UUID(source_id))]


@pytest.mark.core
@pytest.mark.parametrize("operation", ["retry", "reprocess", "forced-upload", "channel-rules"])
def test_reactivation_refuses_another_active_interpretation(uploads, tmp_path, operation):
    client, engine, _ = uploads
    if operation == "channel-rules":
        run_id, failed, utc, newer = _failed_profile_uploads(client, engine, tmp_path)
        repaired = apply(client, {}, utc["data_source_id"], newer)
        assert repaired.status_code == 202, repaired.text
        active = repaired.json()
        utc_job_id = active["id"]
        response = apply(client, {}, failed["data_source_id"], newer)
    else:
        run_id, content, failed = _failed_pacific_upload(client, engine)
        active = _attached(client, run_id, content=content, timezone="UTC")
        utc_job_id = active["job_id"]
        response = _reactivate(client, run_id, content, failed, operation)

    assert active["status"] == "pending"
    utc_source_id = active["data_source_id"]
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "source_interpretation_conflict"
    assert detail["data_source_id"] == utc_source_id
    assert utc_source_id in detail["message"]
    pacific = _job(engine, failed["id"])
    assert pacific is not None and pacific.status == failed["status"]
    _assert_only_active_job(engine, run_id, utc_job_id, utc_source_id)


def test_concurrent_channel_rules_applies_admit_only_one_interpretation(uploads, tmp_path):
    client, engine, _ = uploads
    run_id, pacific, utc, newer = _failed_profile_uploads(client, engine, tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool, Session(engine) as blocker:
        blocker.execute(select(Run.id).where(Run.id == UUID(run_id)).with_for_update())
        attempts = [
            pool.submit(apply, client, {}, job["data_source_id"], newer) for job in (pacific, utc)
        ]
        wait_for_lock_waiters(blocker, minimum_waiters=2)
        blocker.commit()
        accepted, refused = sorted(
            (attempt.result(timeout=30) for attempt in attempts),
            key=lambda response: response.status_code,
        )

    assert (accepted.status_code, refused.status_code) == (202, 409), (accepted.text, refused.text)
    winner = accepted.json()
    detail = refused.json()["detail"]
    assert (detail["code"], detail["data_source_id"]) == (
        "source_interpretation_conflict",
        winner["data_source_id"],
    )
    _assert_only_active_job(engine, run_id, winner["id"], winner["data_source_id"])


@pytest.mark.parametrize("operation", ["retry", "reprocess", "forced-upload"])
def test_concurrent_upload_and_reactivation_lock_the_run_first(uploads, operation):
    client, engine, _ = uploads
    run_id, content, failed = _failed_pacific_upload(client, engine)

    with ThreadPoolExecutor(max_workers=2) as pool, Session(engine) as blocker:
        blocker.execute(select(Run.id).where(Run.id == UUID(run_id)).with_for_update())
        reactivation = pool.submit(_reactivate, client, run_id, content, failed, operation)
        wait_for_blocked_session(blocker)
        blocker.execute(
            select(DataSource.id)
            .where(DataSource.id == UUID(failed["data_source_id"]))
            .with_for_update(nowait=True)
        ).one()
        blocker.execute(
            select(IngestionJob.id)
            .where(IngestionJob.id == UUID(failed["id"]))
            .with_for_update(nowait=True)
        ).one()
        upload = pool.submit(_plain_upload, client, run_id=run_id, content=content, timezone="UTC")
        wait_for_lock_waiters(blocker, minimum_waiters=2)
        blocker.commit()
        accepted, refused = sorted(
            (reactivation.result(timeout=30), upload.result(timeout=30)),
            key=lambda response: response.status_code,
        )

    assert (accepted.status_code, refused.status_code) == (202, 409), (accepted.text, refused.text)
    detail = refused.json()["detail"]
    assert detail["code"] == "source_interpretation_conflict"
    assert detail["data_source_id"] == accepted.json()["data_source_id"]


@pytest.mark.parametrize("target", ["hidden", "unknown", "malformed"])
def test_hidden_run_is_404_before_capacity(uploads, tmp_path, target):
    client, engine, _ = uploads
    _upload_capacity(engine, tmp_path, minimum_free_bytes=2**62)
    run_id = {
        "hidden": lambda: _new_run(engine, workspace_id=COMPANY_HISTORY_ID),
        "unknown": lambda: str(UUID(int=999)),
        "malformed": lambda: "not-a-uuid",
    }[target]()
    before = _row_counts(engine, QUEUE_MODELS)

    response = _plain_upload(client, run_id=run_id)

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _reservation_states(engine) == []
    assert _row_counts(engine, QUEUE_MODELS) == before
