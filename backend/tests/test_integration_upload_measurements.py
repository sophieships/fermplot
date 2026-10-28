import errno
import hashlib
import io
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.upload import resolve_upload_path
from app.core.csv_processor import CSVProcessor
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import AuditLog, DataSource, IngestionJob, Run, TargetType, UploadedFile
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, register_ingest_principal


def _post_upload(
    client,
    api_key: str,
    filename: str,
    csv_content: str,
    timezone: str | None = "UTC",
    run_id: str | None = None,
    force_reprocess: bool = False,
):
    data = {}
    if timezone is not None:
        data["timezone"] = timezone
    if run_id is not None:
        data["run_id"] = run_id
    if force_reprocess:
        data["force_reprocess"] = "true"

    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data=data,
        files=files,
        headers=keyed({"X-Api-Key": api_key}),
    )


def _create_run(name: str, timezone: str | None = "UTC") -> str:
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name=name,
            status="completed",
            timezone=timezone,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return str(run.id)


def _run_next_ingestion(
    *, pipeline_cls: type[IngestionPipeline] = IngestionPipeline
) -> IngestionJob:
    """Run exactly one committed queue item through the separate worker boundary."""
    with SessionLocal() as db:
        result = IngestionWorker(
            db,
            pipeline_cls=pipeline_cls,
            heartbeat_session_factory=None,
        ).run_once()
        assert isinstance(result, IngestionJob)
        return result


def _job_detail(client, api_key: str, job_id: str) -> dict:
    response = client.get(
        f"/api/ingestions/{job_id}",
        headers={"X-Api-Key": api_key},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _set_api_key(monkeypatch, api_key: str) -> None:
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)
    register_ingest_principal(api_key)


@pytest.mark.integration
def test_upload_populates_measurements(requires_postgres, client, monkeypatch):
    monkeypatch.setenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00Z")
    with SessionLocal() as db:
        seed_metrics(db)

    api_key = "test-integration-key"
    _set_api_key(monkeypatch, api_key)

    csv_content = """Time (h),Glucose (g/L),OD 600
0,13.0,0.10
2,15.0,0.25
"""

    response = _post_upload(client, api_key, "test.csv", csv_content)
    assert response.status_code == 202, response.text
    payload = response.json()
    file_id = payload["file_id"]

    assert payload["is_duplicate"] is False
    assert payload["data_source_id"]
    assert payload["run_id"]
    assert payload["status"] == "pending"

    from app.models.domain import Measurement

    with SessionLocal() as db:
        assert db.query(Measurement).filter(Measurement.file_id == file_id).count() == 0
        assert db.get(Run, payload["run_id"]).data_revision == 0

    _run_next_ingestion()
    detail = _job_detail(client, api_key, payload["job_id"])
    assert detail["status"] == "completed"
    assert detail["result"]["data_revision"] == "1"
    assert detail["result"]["rows_processed"] == 2

    with SessionLocal() as db:
        rows = db.query(Measurement).filter(Measurement.file_id == file_id).all()
        assert len(rows) >= 4

        times = sorted([row.time_hours for row in rows if row.time_hours is not None])
        assert times, "No timestamps stored"

        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        assert uploaded_file is not None
        assert uploaded_file.file_path is not None
        full_path = resolve_upload_path(uploaded_file.file_path)
        assert full_path.exists()

        data_source = db.query(DataSource).filter(DataSource.uploaded_file_id == file_id).first()
        assert data_source is not None
        assert str(data_source.run_id) == payload["run_id"]
        assert str(data_source.id) == payload["data_source_id"]
        assert uploaded_file.file_path == f"{data_source.id}/test.csv"
        assert db.get(Run, data_source.run_id).data_revision == 1


@pytest.mark.integration
def test_naive_timestamps_persist_declared_zone_utc_instants(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Winter and summer wall times persist with the declared zone's offsets (#632)."""

    from app.models.domain import Measurement

    api_key = "test-naive-zone-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    csv_content = (
        "Timestamp,OD 600\n"
        "2025-01-15T08:00:00,0.10\n"
        "2025-07-15T08:00:00,0.25\n"
    )

    response = _post_upload(
        client,
        api_key,
        "naive-zone.csv",
        csv_content,
        timezone="America/Los_Angeles",
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["interpretation"]["timezone"] == "America/Los_Angeles"
    _run_next_ingestion()

    with SessionLocal() as db:
        rows = (
            db.query(Measurement)
            .filter(Measurement.file_id == payload["file_id"])
            .order_by(Measurement.ts_utc)
            .all()
        )
        assert [row.ts_utc for row in rows] == [
            datetime(2025, 1, 15, 16, tzinfo=UTC),
            datetime(2025, 7, 15, 15, tzinfo=UTC),
        ]
        assert [row.ts_raw for row in rows] == [
            "2025-01-15T08:00:00",
            "2025-07-15T08:00:00",
        ]
        assert {row.timezone for row in rows} == {"America/Los_Angeles"}


@pytest.mark.integration
def test_naive_timestamp_without_upload_timezone_fails_with_stable_code(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-naive-no-zone-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    response = _post_upload(
        client,
        api_key,
        "naive-no-zone.csv",
        "Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n",
        timezone=None,
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["interpretation"]["timezone"] is None

    with pytest.raises(ValueError, match="declared no IANA timezone"):
        _run_next_ingestion()

    with SessionLocal() as db:
        job = db.get(IngestionJob, payload["job_id"])
        assert job.error_detail["code"] == "timestamp_timezone_required"
        assert job.error_detail["row"] == 2


@pytest.mark.integration
def test_upload_does_not_parse_in_request_and_worker_failure_preserves_file(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-validation-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    def fail_parse(self, file_path: str):
        raise AssertionError("request handler parsed the upload")

    monkeypatch.setattr(CSVProcessor, "parse_to_raw", fail_parse)

    csv_content = """Time (h),Glucose (g/L)
0,13.0
"""

    response = _post_upload(client, api_key, "validation-failure.csv", csv_content)

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "pending"
    stored_files = list(tmp_path.rglob("validation-failure.csv"))
    assert len(stored_files) == 1

    with SessionLocal() as db:
        uploaded_file = db.get(UploadedFile, payload["file_id"])
        assert uploaded_file.status == "processing"
        assert db.get(Run, payload["run_id"]).status == "draft"
        assert db.get(IngestionJob, payload["job_id"]).status == "pending"


@pytest.mark.integration
def test_upload_pipeline_failure_preserves_durable_file(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-pipeline-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    def fail_pipeline(
        self,
        file_path: str,
        data_source_id: str,
        run_id: str,
        timezone: str,
        actor: str,
        **kwargs,
    ):
        raise RuntimeError("pipeline exploded")

    class FailingPipeline(IngestionPipeline):
        run = fail_pipeline

    csv_content = """Time (h),Glucose (g/L)
0,13.0
"""

    response = _post_upload(client, api_key, "pipeline-failure.csv", csv_content)

    assert response.status_code == 202, response.text
    with pytest.raises(RuntimeError, match="pipeline exploded"):
        _run_next_ingestion(pipeline_cls=FailingPipeline)
    stored_files = list(tmp_path.rglob("pipeline-failure.csv"))
    assert len(stored_files) == 1
    assert stored_files[0].read_text() == csv_content

    with SessionLocal() as db:
        uploaded_file = (
            db.query(UploadedFile)
            .filter(UploadedFile.filename == "pipeline-failure.csv")
            .order_by(UploadedFile.created_at.desc())
            .first()
        )
        data_source = (
            db.query(DataSource).filter(DataSource.uploaded_file_id == uploaded_file.id).one()
        )
        job = db.query(IngestionJob).filter(IngestionJob.data_source_id == data_source.id).one()

        assert uploaded_file.id == data_source.uploaded_file_id
        failed_run = db.get(Run, data_source.run_id)
        assert failed_run.name == "pipeline-failure"
        assert failed_run.data_revision == 0
        assert job.status == "pending"
        assert job.failure_kind == "transient"
        assert job.job_attempt == 1
        assert job.last_error_type == "RuntimeError"
        assert job.last_error_message == "pipeline exploded"
        # Still `processing`: the queue holds the job for another attempt, and
        # `failed` would tell the uploader the work is over (#650).
        assert uploaded_file.status == "processing"
        assert uploaded_file.upload_metadata["ingestion_error_code"] == (
            "ingestion_worker_failed"
        )
        # `GET /data/{file_id}` returns this metadata whole, so the cause is built
        # from the failure code and never from the exception text.
        ingestion_error = uploaded_file.upload_metadata["ingestion_error"]
        assert ingestion_error == (
            "Ingestion could not be completed. Retry later or contact an administrator."
        )
        assert "pipeline exploded" not in ingestion_error
        uploaded_file_id = uploaded_file.id
        job.available_at = datetime.now(UTC)
        db.commit()

    _run_next_ingestion()

    with SessionLocal() as db:
        uploaded_file = db.get(UploadedFile, uploaded_file_id)
        assert uploaded_file.status == "completed"
        # The retry's own result is what this upload reports; the cause the
        # transient attempt recorded is not still on a completed upload.
        assert "ingestion_error" not in uploaded_file.upload_metadata
        assert "ingestion_error_code" not in uploaded_file.upload_metadata


@pytest.mark.integration
def test_upload_with_valid_run_id_attaches_to_existing_run(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-existing-run-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("existing-run-attach")
    csv_content = """Time (h),Glucose (g/L)
0,13.0
1,12.5
"""

    response = _post_upload(
        client,
        api_key,
        "existing-run.csv",
        csv_content,
        run_id=run_id,
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["run_id"] == run_id
    assert payload["is_duplicate"] is False
    _run_next_ingestion()
    assert _job_detail(client, api_key, payload["job_id"])["result"]["data_revision"] == "1"

    with SessionLocal() as db:
        run = db.query(Run).filter(Run.id == run_id).first()
        assert run is not None
        data_sources = db.query(DataSource).filter(DataSource.run_id == run_id).all()
        assert len(data_sources) == 1
        assert str(data_sources[0].id) == payload["data_source_id"]


@pytest.mark.integration
def test_upload_with_invalid_run_id_returns_404(requires_postgres, client, monkeypatch):
    api_key = "test-invalid-run-key"
    _set_api_key(monkeypatch, api_key)

    csv_content = """Time (h),Glucose (g/L)
0,13.0
"""

    response = _post_upload(
        client,
        api_key,
        "missing-run.csv",
        csv_content,
        run_id=str(uuid4()),
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"code": "not_found"}


@pytest.mark.integration
def test_duplicate_checksum_in_same_run_returns_existing_data_source(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-duplicate-run-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("duplicate-check-run")
    csv_content = """Time (h),OD 600
0,0.10
1,0.25
"""

    first = _post_upload(client, api_key, "duplicate.csv", csv_content, run_id=run_id)
    second = _post_upload(client, api_key, "duplicate.csv", csv_content, run_id=run_id)

    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text

    first_payload = first.json()
    second_payload = second.json()

    assert second_payload["is_duplicate"] is True
    assert second_payload["run_id"] == run_id
    assert second_payload["data_source_id"] == first_payload["data_source_id"]
    assert second_payload["file_id"] == first_payload["file_id"]
    assert second_payload["job_id"] == first_payload["job_id"]

    _run_next_ingestion()
    detail = _job_detail(client, api_key, first_payload["job_id"])
    assert detail["result"]["data_revision"] == "1"

    with SessionLocal() as db:
        assert db.query(DataSource).filter(DataSource.run_id == run_id).count() == 1
        assert db.get(Run, run_id).data_revision == 1
        assert (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == first_payload["data_source_id"])
            .count()
            == 1
        )

    stored_files = list(tmp_path.rglob("duplicate.csv"))
    assert len(stored_files) == 1


@pytest.mark.integration
def test_same_bytes_under_another_timezone_are_refused_while_the_source_is_active(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-reinterpreted-source-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("reinterpreted-source-run")
    csv_content = "Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n2025-01-15T09:00:00,0.25\n"

    first = _post_upload(client, api_key, "profile.csv", csv_content, run_id=run_id)
    assert first.status_code == 202, first.text
    source_id = first.json()["data_source_id"]
    _run_next_ingestion()

    refused = _post_upload(
        client,
        api_key,
        "profile.csv",
        csv_content,
        timezone="America/Chicago",
        run_id=run_id,
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {
        "code": "source_interpretation_conflict",
        "message": (
            f"Source {source_id} in this run holds the same file under a different "
            "interpretation. Upload this file to a new run instead."
        ),
        "data_source_id": source_id,
    }

    repeated = _post_upload(client, api_key, "profile.csv", csv_content, run_id=run_id)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["is_duplicate"] is True
    assert repeated.json()["data_source_id"] == source_id

    with SessionLocal() as db:
        sources = db.query(DataSource).filter(DataSource.run_id == run_id).all()
        assert [str(source.id) for source in sources] == [source_id]
        assert db.get(Run, run_id).data_revision == 1
    assert len(list(tmp_path.rglob("profile.csv"))) == 1


@pytest.mark.integration
def test_same_bytes_under_another_timezone_are_accepted_after_the_source_failed(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-reinterpreted-failed-source-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("reinterpreted-failed-source-run", timezone=None)
    csv_content = "Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n2025-01-15T09:00:00,0.25\n"

    first = _post_upload(client, api_key, "naive.csv", csv_content, timezone=None, run_id=run_id)
    assert first.status_code == 202, first.text
    with pytest.raises(ValueError, match="declared no IANA timezone"):
        _run_next_ingestion()

    second = _post_upload(client, api_key, "naive.csv", csv_content, timezone="UTC", run_id=run_id)

    assert second.status_code == 202, second.text
    assert second.json()["is_duplicate"] is False
    assert second.json()["data_source_id"] != first.json()["data_source_id"]
    assert second.json()["interpretation"]["timezone"] == "UTC"


@pytest.mark.integration
def test_duplicate_upload_without_uploaded_file_returns_null_file_id(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The reused `data_source_id` is what the client navigates to without a file (#490)."""
    api_key = "test-duplicate-null-file-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    csv_content = """Time (h),OD 600
0,0.10
1,0.25
"""
    checksum = hashlib.sha256(csv_content.encode("utf-8")).hexdigest()
    run_id = _create_run("duplicate-without-uploaded-file")

    with SessionLocal() as db:
        data_source = DataSource(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            uploaded_file_id=None,
            source_type="csv_upload",
            source_kind="timeseries",
            interpretation_timezone="UTC",
            timestamp_policy="strict_iso8601_v1",
            parser_version="fermplot_csv_v2",
            source_name="duplicate-null-file.csv",
            checksum=checksum,
        )
        db.add(data_source)
        db.commit()
        db.refresh(data_source)
        data_source_id = str(data_source.id)

    response = _post_upload(
        client,
        api_key,
        "duplicate-null-file.csv",
        csv_content,
        run_id=run_id,
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["is_duplicate"] is True
    assert payload["file_id"] is None
    assert payload["run_id"] == run_id
    assert payload["data_source_id"] == data_source_id


@pytest.mark.integration
def test_duplicate_upload_persists_missing_run_timezone_backfill(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-duplicate-timezone-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    csv_content = """Time (h),OD 600
0,0.10
1,0.25
"""
    checksum = hashlib.sha256(csv_content.encode("utf-8")).hexdigest()
    run_id = _create_run("duplicate-timezone-backfill", timezone=None)

    with SessionLocal() as db:
        uploaded_file = UploadedFile(
            workspace_id=INGEST_WORKSPACE_ID,
            filename="duplicate-timezone.csv",
            file_size=len(csv_content.encode("utf-8")),
            status="completed",
            upload_metadata={
                "total_rows": 2,
                "original_columns": ["Time (h)", "OD 600"],
                "time_ranges": {"OD 600": [0.0, 1.0]},
                "resolution_status": {
                    "resolved": ["OD 600"],
                    "auto_created": [],
                    "ambiguous": {},
                    "fallback": [],
                },
                "timezone": "America/Chicago",
            },
        )
        db.add(uploaded_file)
        db.flush()

        data_source = DataSource(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            uploaded_file_id=uploaded_file.id,
            source_type="csv_upload",
            source_kind="timeseries",
            interpretation_timezone="America/Chicago",
            timestamp_policy="strict_iso8601_v1",
            parser_version="fermplot_csv_v2",
            source_name="duplicate-timezone.csv",
            checksum=checksum,
        )
        db.add(data_source)
        db.commit()

    response = _post_upload(
        client,
        api_key,
        "duplicate-timezone.csv",
        csv_content,
        timezone="America/Chicago",
        run_id=run_id,
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_duplicate"] is True

    with SessionLocal() as db:
        run = db.query(Run).filter(Run.id == run_id).first()
        assert run is not None
        assert run.timezone == "America/Chicago"


@pytest.mark.integration
def test_duplicate_checksum_in_same_run_force_reprocess_reuses_data_source(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-force-reprocess-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("force-reprocess-run")
    csv_content = """Time (h),OD 600
0,0.10
1,0.25
"""

    first = _post_upload(client, api_key, "reprocess.csv", csv_content, run_id=run_id)
    assert first.status_code == 202, first.text
    first_payload = first.json()
    _run_next_ingestion()
    assert _job_detail(client, api_key, first_payload["job_id"])["result"]["data_revision"] == "1"

    second = _post_upload(
        client,
        api_key,
        "reprocess.csv",
        csv_content,
        run_id=run_id,
        force_reprocess=True,
    )

    assert second.status_code == 202, second.text

    second_payload = second.json()

    assert second_payload["is_duplicate"] is True
    assert second_payload["run_id"] == run_id
    assert second_payload["data_source_id"] == first_payload["data_source_id"]
    assert second_payload["file_id"] == first_payload["file_id"]
    _run_next_ingestion()
    assert _job_detail(client, api_key, second_payload["job_id"])["result"]["data_revision"] == "2"

    with SessionLocal() as db:
        assert db.query(DataSource).filter(DataSource.run_id == run_id).count() == 1
        jobs = (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == first_payload["data_source_id"])
            .all()
        )
        assert len(jobs) == 2
        statuses = sorted(job.status for job in jobs)
        assert statuses == ["completed", "superseded"]
        assert db.get(Run, run_id).data_revision == 2


@pytest.mark.integration
def test_duplicate_checksum_in_different_runs_creates_new_data_source(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-different-run-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_one_id = _create_run("duplicate-across-run-one")
    run_two_id = _create_run("duplicate-across-run-two")
    csv_content = """Time (h),OD 600
0,0.10
1,0.25
"""

    first = _post_upload(client, api_key, "shared.csv", csv_content, run_id=run_one_id)
    second = _post_upload(client, api_key, "shared.csv", csv_content, run_id=run_two_id)

    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text

    first_payload = first.json()
    second_payload = second.json()

    assert first_payload["data_source_id"] != second_payload["data_source_id"]
    assert first_payload["run_id"] == run_one_id
    assert second_payload["run_id"] == run_two_id

    _run_next_ingestion()
    _run_next_ingestion()

    with SessionLocal() as db:
        first_ds = (
            db.query(DataSource).filter(DataSource.id == first_payload["data_source_id"]).first()
        )
        second_ds = (
            db.query(DataSource).filter(DataSource.id == second_payload["data_source_id"]).first()
        )
        assert first_ds is not None
        assert second_ds is not None
        assert str(first_ds.run_id) == run_one_id
        assert str(second_ds.run_id) == run_two_id
        assert first_ds.checksum == second_ds.checksum


@pytest.mark.integration
def test_upload_multiple_files_to_existing_run_create_separate_data_sources(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-multi-file-run-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("existing-run-multi-file")

    first = _post_upload(
        client,
        api_key,
        "first.csv",
        "Time (h),Glucose (g/L)\n0,13.0\n",
        run_id=run_id,
    )
    second = _post_upload(
        client,
        api_key,
        "second.csv",
        "Time (h),OD 600\n0,0.10\n",
        run_id=run_id,
    )

    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text

    first_payload = first.json()
    second_payload = second.json()

    assert first_payload["run_id"] == run_id
    assert second_payload["run_id"] == run_id
    assert first_payload["data_source_id"] != second_payload["data_source_id"]

    _run_next_ingestion()
    _run_next_ingestion()

    with SessionLocal() as db:
        assert db.query(DataSource).filter(DataSource.run_id == run_id).count() == 2


@pytest.mark.integration
def test_malformed_upload_dead_letters_with_its_code_and_a_failed_upload(
    requires_postgres, client, monkeypatch, tmp_path
):
    """#650, #661."""
    api_key = "test-malformed-upload-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    response = _post_upload(
        client,
        api_key,
        "duplicate-instant.csv",
        "Timestamp,OD 600\n2025-01-15T08:00:00Z,0.10\n2025-01-15T08:00:00Z,0.25\n",
    )
    assert response.status_code == 202, response.text
    payload = response.json()

    with SessionLocal() as db:
        with pytest.raises(Exception, match="two values at"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = _job_detail(client, api_key, payload["job_id"])
    assert detail["status"] == "dead_letter"
    assert detail["failure_kind"] == "permanent"
    assert detail["error_code"] == "duplicate_timestamp"
    assert detail["current_step"] == "parse"
    assert detail["job_attempt"] == 1

    with SessionLocal() as db:
        uploaded_file = db.get(UploadedFile, payload["file_id"])
        assert uploaded_file.status == "failed"
        assert uploaded_file.upload_metadata["ingestion_error_code"] == "duplicate_timestamp"
        job = db.get(IngestionJob, payload["job_id"])
        assert job.terminal_failure is True
        assert job.lease_owner is None


@pytest.mark.integration
def test_a_missing_source_file_surfaces_its_code_through_the_job_resource(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-missing-source-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    response = _post_upload(
        client,
        api_key,
        "vanished.csv",
        "Time (h),OD 600\n0,0.10\n1,0.25\n",
    )
    assert response.status_code == 202, response.text
    payload = response.json()

    stored = list(tmp_path.rglob("vanished.csv"))
    assert len(stored) == 1
    stored[0].unlink()

    with SessionLocal() as db:
        with pytest.raises(FileNotFoundError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = _job_detail(client, api_key, payload["job_id"])
    assert detail["error_code"] == "source_file_missing"
    assert detail["current_step"] == "intake"
    assert detail["safe_error_message"] == "The retained source file is unavailable."
    assert detail["status"] == "dead_letter"

    with SessionLocal() as db:
        uploaded_file = db.get(UploadedFile, payload["file_id"])
        assert uploaded_file.status == "failed"
        assert uploaded_file.upload_metadata["ingestion_error_code"] == "source_file_missing"
        assert str(tmp_path) not in uploaded_file.upload_metadata["ingestion_error"]


@pytest.mark.integration
def test_failed_upload_cleanup_is_recorded_durably(requires_postgres, client, monkeypatch):
    api_key = "cleanup-failure-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(
        upload_endpoint, "enqueue_ingestion_job", Mock(side_effect=ValueError("bad upload"))
    )
    filename = "upload-with-a-filename-longer-than-twenty-seven-characters.csv"
    unlink = Path.unlink
    failed_paths = []

    def refuse_temp(path, *args, **kwargs):
        if path.name == filename:
            failed_paths.append(path)
            raise PermissionError(errno.EACCES, "Permission denied")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_temp)

    response = _post_upload(client, api_key, filename, "Time (h),OD 600\n0,0.1\n")

    assert response.status_code == 500
    with SessionLocal() as db:
        row = db.query(AuditLog).filter_by(target_type=TargetType.UPLOAD).one()
        assert UUID(row.target_id).version == 4
        assert row.workspace_id == INGEST_WORKSPACE_ID
        assert row.after_json == {
            "outcome": "cleanup_failed",
            "path": f"{failed_paths[0].parent.name}/{filename}",
            "errno": errno.EACCES,
            "error": "PermissionError",
        }
