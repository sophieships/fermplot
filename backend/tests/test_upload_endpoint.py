"""Unit coverage for the bounded, asynchronous upload request path."""

import errno
import hashlib
import inspect
import io
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import Headers, UploadFile

from app.api.endpoints import upload as upload_endpoint
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile as UploadedFileModel
from app.schemas.auth import Principal
from app.schemas.bioprocess import ResolutionStatus
from tests.db_doubles import FakeQuery


class _FakeDB:
    def __init__(self, objects=None, active_jobs=None):
        self._added = []
        self._objects = objects or {}
        self._active_jobs = list(active_jobs or [])
        self.committed = False
        self.rolled_back = False

    def get_bind(self):
        return None

    def query(self, model):
        return FakeQuery(self._active_jobs if model is IngestionJob else [])

    def add(self, obj):
        self._added.append(obj)

    def execute(self, statement, params=None):
        self.statement = statement

    def flush(self):
        for obj in self._added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()

    def get(self, model, identifier):
        for obj in self._added:
            if isinstance(obj, model) and str(obj.id) == str(identifier):
                return obj
        return self._objects.get((model, UUID(str(identifier))))

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _upload(content: bytes, filename: str = "data.csv") -> UploadFile:
    return UploadFile(
        filename=filename,
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )


def _prepare(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(upload_endpoint, "log_event", lambda *args, **kwargs: True)
    monkeypatch.setattr(upload_endpoint, "reserve_retained_upload", lambda *args, **kwargs: None)


def _call_upload(
    actor: Principal,
    upload: UploadFile,
    db: _FakeDB,
    *,
    run_id: str | None = None,
    force_reprocess: bool = False,
    file_kind: str = "timeseries",
    timezone: str | None = "UTC",
):
    handler = inspect.unwrap(upload_endpoint.upload_file)
    return handler(
        request=SimpleNamespace(),
        response=Response(),
        file=upload,
        run_id=run_id,
        force_reprocess=force_reprocess,
        timezone=timezone,
        file_kind=file_kind,
        destination=None,
        idempotency_key=None,
        if_match=None,
        actor=actor,
        db=db,
    )


def test_stream_upload_to_disk_writes_checksum():
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    destination = io.BytesIO()
    checksum = upload_endpoint._stream_upload_to_disk(_upload(content), destination)
    assert checksum == hashlib.sha256(content).hexdigest()
    assert destination.getvalue() == content


def test_build_time_ranges_uses_parse_metadata():
    result = {
        "metadata": {
            "variables": [
                {"column_name": "OD 600", "time_range": [0.0, 24.0]},
                {"column_name": "pH", "time_range": [1.0, 20.0]},
            ]
        }
    }
    assert upload_endpoint._build_time_ranges(result) == {
        "OD 600": [0.0, 24.0],
        "pH": [1.0, 20.0],
    }


def test_resolve_resolution_status_uses_preparsed_columns(monkeypatch):
    resolutions = {
        "OD 600": ("od600", "resolved", None),
        "X": ("x", "fallback", None),
    }
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "_resolve_variable",
        lambda self, column: resolutions[column],
    )
    status = upload_endpoint._resolve_resolution_status(
        {"metadata": {"variables": [{"column_name": "OD 600"}, {"column_name": "X"}]}},
        _FakeDB(),
    )
    assert status.resolved == ["OD 600"]
    assert status.fallback == ["X"]


@pytest.mark.parametrize(
    ("constraint", "message", "expected"),
    [
        ("ix_data_sources_run_checksum_interpretation", "constraint", True),
        ("another_constraint", "constraint", False),
        (None, "ix_data_sources_run_checksum_interpretation", True),
    ],
)
def test_is_duplicate_checksum_integrity_error(constraint, message, expected):
    original = Exception(message)
    if constraint:
        original.diag = SimpleNamespace(constraint_name=constraint)
    error = IntegrityError("insert", {}, original)
    assert upload_endpoint._is_duplicate_checksum_integrity_error(error) is expected


def test_load_response_data_defaults_none_metadata():
    rows, columns, ranges, resolution = upload_endpoint._load_response_data(
        None, None, _FakeDB()
    )
    assert (rows, columns, ranges) == (0, [], {})
    assert resolution == ResolutionStatus()


@pytest.mark.parametrize(
    ("requested", "run_timezone", "expected"),
    [
        (None, None, None),
        ("America/Chicago", None, "America/Chicago"),
        (None, "America/New_York", None),
    ],
)
def test_resolve_effective_timezone_matrix(monkeypatch, requested, run_timezone, expected):
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    run = (
        Run(id=uuid4(), name="Timezone Run", status="completed", timezone=run_timezone)
        if run_timezone
        else None
    )
    assert upload_endpoint._resolve_effective_timezone(_FakeDB(), requested, run) == expected


def test_upload_rejects_missing_filename(principal_factory):
    upload = _upload(b"Time (h),OD 600\n0,0.1\n")
    upload.filename = None
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), upload, _FakeDB())
    assert caught.value.status_code == 400


def test_upload_maps_actor_resolution_error_to_http(monkeypatch, tmp_path, principal_factory):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        upload_endpoint,
        "resolve_audit_actor_name",
        lambda actor, context: (_ for _ in ()).throw(ValueError("missing display name")),
    )
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), _upload(b"Time (h),OD 600\n0,0.1\n"), _FakeDB())
    assert caught.value.status_code == 401
    assert list(tmp_path.rglob("*")) == []


def test_new_upload_commits_durable_resources_without_parsing_or_running(monkeypatch, tmp_path, principal_factory):
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("HTTP request must not parse")
        ),
    )
    db = _FakeDB()
    result = _call_upload(principal_factory("technician"), _upload(content, "queued.csv"), db)

    assert result.status == "pending"
    assert result.job_id
    assert db.committed is True
    uploaded_file = next(obj for obj in db._added if isinstance(obj, UploadedFileModel))
    run = next(obj for obj in db._added if isinstance(obj, Run))
    source = next(obj for obj in db._added if isinstance(obj, DataSource))
    job = next(obj for obj in db._added if isinstance(obj, IngestionJob))
    assert uploaded_file.status == "processing"
    assert run.status == "draft"
    assert job.status == "pending"
    assert job.step_details["worker"]["kind"] == "ingest"
    assert (tmp_path / str(source.id) / "queued.csv").read_bytes() == content


def test_malformed_csv_is_accepted_for_worker_validation(monkeypatch, tmp_path, principal_factory):
    _prepare(monkeypatch, tmp_path)
    result = _call_upload(principal_factory("technician"), _upload(b"not,a,valid,timeseries\n", "malformed.csv"), _FakeDB())
    assert result.status == "pending"
    assert result.filename == "malformed.csv"


def test_assay_upload_queues_assay_worker_without_prevalidation(monkeypatch, tmp_path, principal_factory):
    _prepare(monkeypatch, tmp_path)
    db = _FakeDB()
    result = _call_upload(
        principal_factory("technician"),
        _upload(b"sample_code,value\nS-1,4.2\n", "assay.csv"),
        db,
        file_kind="assay",
    )
    job = next(obj for obj in db._added if isinstance(obj, IngestionJob))
    assert result.status == "pending"
    assert job.step_details["worker"]["kind"] == "assay"


def test_forced_duplicate_queues_reprocess_without_executing_it(monkeypatch, tmp_path, principal_factory):
    content = b"Time (h),OD 600\n0,0.1\n"
    _prepare(monkeypatch, tmp_path)
    existing_file = UploadedFileModel(id=uuid4(), filename="duplicate.csv", status="completed")
    workspace_id = uuid4()
    run = Run(id=uuid4(), name="Existing", status="completed", timezone="UTC", workspace_id=workspace_id)
    source = DataSource(
        id=uuid4(),
        run_id=run.id,
        workspace_id=workspace_id,
        uploaded_file_id=existing_file.id,
        source_type="csv_upload",
        source_kind="timeseries",
        interpretation_timezone="UTC",
        timestamp_policy="strict_iso8601_v1",
        parser_version="fermplot_csv_v2",
        source_name="duplicate.csv",
        checksum=hashlib.sha256(content).hexdigest(),
    )
    db = _FakeDB(
        objects={
            (UploadedFileModel, existing_file.id): existing_file,
            (DataSource, source.id): source,
        }
    )
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", lambda db, run_id: run)
    monkeypatch.setattr(upload_endpoint, "_find_duplicate_datasource", lambda *args: source)

    result = _call_upload(
        principal_factory("technician", workspace_id=workspace_id),
        _upload(content, "duplicate.csv"), db, run_id=str(run.id), force_reprocess=True
    )
    job = next(obj for obj in db._added if isinstance(obj, IngestionJob))
    assert result.status == "pending"
    assert result.is_duplicate is True
    assert result.interpretation.kind == "timeseries"
    assert result.interpretation.timezone == "UTC"
    assert result.interpretation.parser_version == "fermplot_csv_v2"
    assert job.step_details["worker"]["kind"] == "reprocess"


@pytest.mark.parametrize(
    ("requested_kind", "requested_timezone", "expected_job_kind"),
    [
        ("assay", "UTC", "assay"),
        ("timeseries", "America/Los_Angeles", "ingest"),
    ],
)
def test_forced_duplicate_with_different_interpretation_creates_new_source(
    monkeypatch,
    tmp_path,
    requested_kind,
    requested_timezone,
    expected_job_kind,
    principal_factory,
):
    content = b"Time (h),OD 600\n0,0.1\n"
    _prepare(monkeypatch, tmp_path)
    workspace_id = uuid4()
    run = Run(id=uuid4(), name="Existing", status="completed", timezone="UTC", workspace_id=workspace_id)
    existing = DataSource(
        id=uuid4(),
        run_id=run.id,
        workspace_id=workspace_id,
        source_type="csv_upload",
        source_kind="timeseries",
        interpretation_timezone="UTC",
        timestamp_policy="strict_iso8601_v1",
        parser_version="fermplot_csv_v2",
        checksum=hashlib.sha256(content).hexdigest(),
    )
    existing_fingerprint = upload_endpoint.stored_interpretation(existing).fingerprint
    db = _FakeDB()
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", lambda db, run_id: run)
    monkeypatch.setattr(
        upload_endpoint,
        "_find_duplicate_datasource",
        lambda db, run_id, checksum, fingerprint: (
            existing if fingerprint == existing_fingerprint else None
        ),
    )

    result = _call_upload(
        principal_factory("technician", workspace_id=workspace_id),
        _upload(content, "reinterpret.csv"),
        db,
        run_id=str(run.id),
        force_reprocess=True,
        file_kind=requested_kind,
        timezone=requested_timezone,
    )

    created_source = next(
        obj for obj in db._added if isinstance(obj, DataSource) and obj is not existing
    )
    job = next(obj for obj in db._added if isinstance(obj, IngestionJob))
    assert result.is_duplicate is False
    assert created_source.source_kind == requested_kind
    assert created_source.interpretation_timezone == requested_timezone
    assert job.step_details["worker"]["kind"] == expected_job_kind


def test_active_duplicate_reuses_the_same_job(monkeypatch, tmp_path, principal_factory):
    content = b"Time (h),OD 600\n0,0.1\n"
    _prepare(monkeypatch, tmp_path)
    existing_file = UploadedFileModel(id=uuid4(), filename="active.csv", status="processing")
    workspace_id = uuid4()
    run = Run(id=uuid4(), name="Existing", status="completed", timezone="UTC", workspace_id=workspace_id)
    source = DataSource(
        id=uuid4(),
        run_id=run.id,
        workspace_id=workspace_id,
        uploaded_file_id=existing_file.id,
        source_type="csv_upload",
        source_kind="timeseries",
        interpretation_timezone="UTC",
        timestamp_policy="strict_iso8601_v1",
        parser_version="fermplot_csv_v2",
        source_name="active.csv",
        checksum=hashlib.sha256(content).hexdigest(),
    )
    active = IngestionJob(id=uuid4(), data_source_id=source.id, status="running")
    db = _FakeDB(
        objects={(UploadedFileModel, existing_file.id): existing_file}, active_jobs=[active]
    )
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", lambda db, run_id: run)
    monkeypatch.setattr(upload_endpoint, "_find_duplicate_datasource", lambda *args: source)

    result = _call_upload(principal_factory("technician", workspace_id=workspace_id), _upload(content, "active.csv"), db, run_id=str(run.id))
    assert result.job_id == str(active.id)
    assert result.status == "running"
    assert not any(isinstance(obj, IngestionJob) for obj in db._added)


@pytest.mark.parametrize("sync", ["file", "destination_dir", "root"])
def test_upload_sync_failure_removes_uncommitted_files(monkeypatch, tmp_path, sync, principal_factory):
    _prepare(monkeypatch, tmp_path)
    db = _FakeDB()

    def fail_sync(target):
        if (
            sync == "file"
            or (sync == "root" and target == tmp_path)
            or (sync == "destination_dir" and target != tmp_path)
        ):
            raise OSError(errno.EIO, "upload sync failed")

    if sync == "file":
        monkeypatch.setattr(os, "fsync", fail_sync)
    else:
        monkeypatch.setattr(upload_endpoint, "fsync_directory", fail_sync)
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), _upload(b"Time (h),OD 600\n0,0.1\n"), db)
    assert caught.value.status_code == 500
    assert db.committed is False
    assert not list(tmp_path.rglob("*.csv*"))


def test_queue_failure_removes_uncommitted_durable_file(monkeypatch, tmp_path, caplog, principal_factory):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        upload_endpoint,
        "enqueue_ingestion_job",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("private_constraint /srv/private.csv driver password parameter")),
    )
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), _upload(b"Time (h),OD 600\n0,0.1\n", "failed.csv"), _FakeDB())
    assert caught.value.status_code == 500
    assert list(tmp_path.rglob("*.csv")) == []
    assert caught.value.detail["code"] == "ingestion_queue_creation_failed"
    assert "private_constraint" not in str(caught.value.detail)
    assert "private_constraint /srv/private.csv driver password parameter" in caplog.text
    assert caught.value.detail["correlation_id"] in caplog.text


def test_queue_failure_removes_the_upload_owner_directory(monkeypatch, tmp_path, principal_factory):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        upload_endpoint,
        "enqueue_ingestion_job",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("queue unavailable")),
    )
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), _upload(b"Time (h),OD 600\n0,0.1\n"), _FakeDB())
    assert caught.value.status_code == 500
    assert [path for path in tmp_path.iterdir() if path.is_dir()] == []


def test_upload_stream_ceiling_applies_without_size_hint(monkeypatch):
    monkeypatch.setattr(upload_endpoint, "MAX_FILE_SIZE", 4)
    destination = io.BytesIO()
    with pytest.raises(HTTPException) as failure:
        upload_endpoint._stream_upload_to_disk(_upload(b"12345"), destination)
    assert failure.value.status_code == 413
    assert destination.getvalue() == b""


@pytest.mark.parametrize("size_hint", [True, False])
@pytest.mark.parametrize("length", [8, 9])
def test_upload_stream_boundary(monkeypatch, tmp_path, size_hint, length, principal_factory):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(upload_endpoint, "MAX_FILE_SIZE", 8)
    monkeypatch.setattr(upload_endpoint, "STREAM_CHUNK_SIZE", 3)
    file = _upload(b"123456789"[:length])
    if not size_hint:
        file.size = None
    if length == 8:
        result = _call_upload(principal_factory("technician"), file, _FakeDB())
        assert result.status == "pending"
    else:
        with pytest.raises(HTTPException) as failure:
            _call_upload(principal_factory("technician"), file, _FakeDB())
        assert failure.value.status_code == 413
        assert not list(tmp_path.rglob("*.csv.tmp"))
        assert not list(tmp_path.rglob("*.csv"))
        assert failure.value.detail == {"code": "upload_too_large"}
