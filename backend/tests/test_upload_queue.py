"""A plain upload queues its durable resources and answers duplicates from current state."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.db.seeds.workspaces import COMPANY_HISTORY_ID
from app.models.domain import AuditAction, DataSource, IngestionJob, Run, TargetType, UploadedFile
from app.services import upload_storage
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.planning_fixtures import planning as planning
from tests.upload_fixtures import (
    NAIVE_CSV,
    PLAIN_CSV,
    QUEUE_MODELS,
    _job,
    _new_run,
    _plain_upload,
    _reservation_states,
    _row_counts,
    _stored_files,
    _upload_audits,
    _upload_capacity,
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
        assert db.get(UploadedFile, UUID(payload["file_id"])).status == "processing"
        assert db.get(Run, UUID(payload["run_id"])).status == "draft"
        assert db.get(DataSource, UUID(payload["data_source_id"])).run_id == UUID(payload["run_id"])
        job = db.get(IngestionJob, UUID(payload["job_id"]))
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


def test_assay_upload_queues_an_assay_job(uploads, tmp_path):
    client, engine, _ = uploads
    response = _plain_upload(
        client, content=b"sample_code,value\nS-1,4.2\n", filename="assay.csv", file_kind="assay"
    )
    _assert_queued(engine, tmp_path, response, filename="assay.csv", worker_kind="assay")
    assert response.json()["interpretation"]["kind"] == "assay"


def test_malformed_csv_is_queued_for_worker_validation(uploads):
    client, _, _ = uploads
    response = _plain_upload(client, content=b"not,a,valid,timeseries\n", filename="malformed.csv")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"


def test_active_duplicate_answers_202_with_the_same_job(uploads):
    client, engine, _ = uploads
    run_id = _new_run(engine)
    first = _attached(client, run_id)
    with Session(engine) as db:
        db.get(Run, UUID(run_id)).timezone = None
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
        assert db.get(Run, UUID(run_id)).timezone == "UTC"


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
            assert db.get(UploadedFile, UUID(response.json()["file_id"])).file_size == ceiling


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
