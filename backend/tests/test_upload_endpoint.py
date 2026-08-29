import hashlib
import inspect
import io
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from starlette.datastructures import Headers, UploadFile
from sqlalchemy.exc import IntegrityError

from app.api.endpoints import upload as upload_endpoint
from app.models.domain import (
    DataSource,
    IngestionJob,
    Run,
    UploadedFile as UploadedFileModel,
)
from app.schemas.auth import Principal
from app.schemas.bioprocess import ResolutionStatus
from app.services.ingestion_pipeline import AssayRowResolutionError
from app.services.run_data_revisions import RunDataRevision


@pytest.fixture(autouse=True)
def _revision_bump(monkeypatch):
    calls = []

    def fake_bump(db, *, workspace_id, run_ids):
        ids = list(run_ids)
        calls.append((workspace_id, ids))
        return (RunDataRevision(run_id=ids[0], data_revision=len(calls)),)

    monkeypatch.setattr(upload_endpoint, "bump_run_data_revisions", fake_bump)
    return calls


class _FakeQuery:
    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return []

    def first(self):
        return None


class _FakeDB:
    def __init__(self, objects=None):
        self._added = []
        self._objects = objects or {}
        self.committed = False
        self.rolled_back = False

    def query(self, model):
        return _FakeQuery()

    def add(self, obj):
        self._added.append(obj)

    def execute(self, statement):
        self.statement = statement

    def flush(self):
        for obj in self._added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()

    def get(self, model, identifier):
        if model is IngestionJob:
            return next(
                (
                    obj
                    for obj in self._added
                    if isinstance(obj, IngestionJob) and obj.id == identifier
                ),
                None,
            )
        return self._objects.get((model, identifier))

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def make_principal(display_name: str = "test-actor") -> Principal:
    """Build a principal for endpoint unit tests."""
    return Principal(
        id=uuid4(),
        display_name=display_name,
        principal_type="service",
        roles=["admin"],
    )


def _make_integrity_error(
    constraint_name: str | None = None,
    fallback_message: str = "constraint",
):
    orig = Exception(fallback_message)
    if constraint_name is not None:
        orig.diag = SimpleNamespace(constraint_name=constraint_name)
    return IntegrityError("INSERT INTO data_sources ...", {}, orig)


def test_stream_upload_to_disk_writes_checksum():
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    upload = UploadFile(
        filename="test.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    destination = io.BytesIO()

    checksum = upload_endpoint._stream_upload_to_disk(upload, destination)

    assert checksum == hashlib.sha256(content).hexdigest()
    assert destination.getvalue() == content


def test_build_time_ranges_uses_parse_metadata():
    pre_result = {
        "metadata": {
            "variables": [
                {
                    "column_name": "OD 600",
                    "unit": None,
                    "point_count": 2,
                    "time_range": [0.0, 1.0],
                },
                {
                    "column_name": "Glucose (g/L)",
                    "unit": "g/L",
                    "point_count": 0,
                    "time_range": None,
                },
            ]
        }
    }

    assert upload_endpoint._build_time_ranges(pre_result) == {
        "OD 600": [0.0, 1.0],
    }


def test_resolve_resolution_status_uses_preparsed_columns(monkeypatch):
    resolved_columns = []

    def fake_resolve(self, column_name: str):
        resolved_columns.append(column_name)
        if column_name == "OD 600":
            return ("od_600", "resolved", None)
        return ("glucose", "ambiguous", ["glucose", "substrate_glucose"])

    monkeypatch.setattr(upload_endpoint.CSVProcessor, "_resolve_variable", fake_resolve)

    pre_result = {
        "metadata": {
            "variables": [
                {
                    "column_name": "OD 600",
                    "unit": None,
                    "point_count": 2,
                    "time_range": [0.0, 1.0],
                },
                {
                    "column_name": "Glucose",
                    "unit": None,
                    "point_count": 1,
                    "time_range": [0.0, 0.0],
                },
            ]
        }
    }

    status = upload_endpoint._resolve_resolution_status(pre_result, _FakeDB())

    assert status == ResolutionStatus(
        resolved=["OD 600"],
        auto_created=[],
        ambiguous={
            "Glucose": {
                "selected": "glucose",
                "candidates": ["glucose", "substrate_glucose"],
            }
        },
        fallback=[],
    )
    assert resolved_columns == ["OD 600", "Glucose"]


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_make_integrity_error("ix_data_sources_run_id_checksum"), True),
        (_make_integrity_error("some_other_constraint"), False),
        (_make_integrity_error(None, "other constraint"), False),
        (_make_integrity_error(None, "ix_data_sources_run_id_checksum"), True),
    ],
)
def test_is_duplicate_checksum_integrity_error(exc, expected):
    assert upload_endpoint._is_duplicate_checksum_integrity_error(exc) is expected


def test_load_response_data_defaults_none_metadata():
    uploaded_file = UploadedFileModel(
        filename="metadata.csv",
        upload_metadata={
            "total_rows": None,
            "original_columns": None,
            "time_ranges": None,
            "resolution_status": None,
        },
    )

    rows_processed, columns_detected, time_ranges, resolution_status = (
        upload_endpoint._load_response_data(uploaded_file, None, _FakeDB())
    )

    assert rows_processed == 0
    assert columns_detected == []
    assert time_ranges == {}
    assert resolution_status == ResolutionStatus()


@pytest.mark.parametrize(
    ("requested_timezone", "run_timezone", "expected_timezone"),
    [
        (None, None, "UTC"),
        ("America/Chicago", None, "America/Chicago"),
        (None, "America/New_York", "America/New_York"),
        ("America/Chicago", "America/New_York", "America/Chicago"),
    ],
)
def test_resolve_effective_timezone_matrix(
    monkeypatch, requested_timezone, run_timezone, expected_timezone
):
    validated_timezones = []

    def fake_validate(timezone: str):
        validated_timezones.append(timezone)

    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", fake_validate)

    run = None
    if run_timezone is not None:
        run = Run(
            id=uuid4(),
            name="Timezone Run",
            status="completed",
            timezone=run_timezone,
        )

    effective_timezone = upload_endpoint._resolve_effective_timezone(
        _FakeDB(),
        requested_timezone,
        run,
    )

    assert effective_timezone == expected_timezone
    assert validated_timezones[-1] == expected_timezone


def test_upload_rejects_missing_filename():
    upload = UploadFile(
        filename=None,
        file=io.BytesIO(b"Time (h),OD 600\n0,0.1\n"),
        size=24,
        headers=Headers({"content-type": "text/csv"}),
    )

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            actor="test-actor",
            db=_FakeDB(),
        )

    assert caught.value.status_code == 400
    assert caught.value.detail == "Filename is required"


def test_upload_maps_actor_resolution_error_to_http(monkeypatch, tmp_path):
    content = b"Time (h),OD 600\n0,0.1\n"
    upload = UploadFile(
        filename="actor.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )

    def _raise_actor_error(actor, context):
        raise ValueError("missing display name")

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "resolve_audit_actor_name", _raise_actor_error)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            actor=make_principal(),
            db=_FakeDB(),
        )

    assert caught.value.status_code == 401
    assert "Cannot determine upload actor identity" in caught.value.detail
    assert list(tmp_path.rglob("*")) == []


def test_upload_success_persists_durable_file_and_stores_path(monkeypatch, tmp_path):
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    upload = UploadFile(
        filename="success.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    pre_result = {
        "success": True,
        "raw_records": [
            {
                "row_index": 0,
                "column_name": "OD 600",
                "time_raw": "0",
                "time_hours": 0.0,
                "ts_utc": None,
                "value_raw": "0.1",
                "value_numeric": 0.1,
                "unit_raw": None,
            },
            {
                "row_index": 1,
                "column_name": "OD 600",
                "time_raw": "1",
                "time_hours": 1.0,
                "ts_utc": None,
                "value_raw": "0.5",
                "value_numeric": 0.5,
                "unit_raw": None,
            },
        ],
        "metadata": {
            "total_rows": 2,
            "original_columns": ["Time (h)", "OD 600"],
            "variables": [
                {
                    "column_name": "OD 600",
                    "unit": None,
                    "point_count": 2,
                    "time_range": [0.0, 1.0],
                }
            ],
        },
    }

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda self, file_path: pre_result,
    )
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "process_file",
        lambda self, file_path: (_ for _ in ()).throw(
            AssertionError("process_file should not be called")
        ),
    )
    monkeypatch.setattr(
        upload_endpoint,
        "_resolve_resolution_status",
        lambda pre_result, db: ResolutionStatus(fallback=["OD 600"]),
    )

    class _FakePipeline:
        def __init__(self, db):
            self.db = db

        def run(self, **kwargs):
            assert Path(kwargs["file_path"]).exists()
            assert kwargs["actor"] == "test-actor"
            kwargs["job"].status = "completed"
            return kwargs["job"]

    monkeypatch.setattr(upload_endpoint, "IngestionPipeline", _FakePipeline)

    cleanup_calls = []
    original_cleanup = upload_endpoint._cleanup_upload_file

    def track_cleanup(path):
        if path is not None:
            cleanup_calls.append(path)
        original_cleanup(path)

    monkeypatch.setattr(upload_endpoint, "_cleanup_upload_file", track_cleanup)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    response = handler(
        request=SimpleNamespace(),
        response=Response(),
        file=upload,
        run_id=None,
        force_reprocess=False,
        timezone="UTC",
        actor=make_principal(),
        db=db,
    )

    assert response.status == "completed"
    assert response.time_ranges == {"OD 600": [0.0, 1.0]}
    assert response.resolution_status.fallback == ["OD 600"]
    assert response.warnings == ["Used fallback naming for 1 columns"]
    assert response.is_duplicate is False
    assert db.committed is True
    assert db.rolled_back is False
    assert cleanup_calls == []

    db_file = next(obj for obj in db._added if isinstance(obj, UploadedFileModel))
    data_source = next(obj for obj in db._added if isinstance(obj, DataSource))
    expected_relative = f"{data_source.id}/success.csv"
    expected_path = tmp_path / str(data_source.id) / "success.csv"

    assert db_file.file_path == expected_relative
    assert response.data_source_id == str(data_source.id)
    assert expected_path.exists()
    assert expected_path.read_bytes() == content
    assert sorted(
        path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file()
    ) == [f"{data_source.id}/success.csv"]


def test_upload_validation_failure_cleans_temporary_file(monkeypatch, tmp_path):
    content = b"Time (h),OD 600\n0,0.1\n"
    upload = UploadFile(
        filename="invalid.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda self, file_path: {"success": False, "error": "invalid csv"},
    )

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            actor=make_principal(),
            db=db,
        )

    assert caught.value.status_code == 400
    assert caught.value.detail == "Failed to process CSV: invalid csv"
    assert list(tmp_path.rglob("*")) == []
    assert db._added == []
    assert db.rolled_back is True
    assert db.committed is False


def test_upload_resolves_concurrent_duplicate_integrity_error(monkeypatch, tmp_path):
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    upload = UploadFile(
        filename="race.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    checksum = hashlib.sha256(content).hexdigest()
    existing_file = UploadedFileModel(
        id=uuid4(),
        filename="race.csv",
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
        },
    )
    existing_data_source = DataSource(
        id=uuid4(),
        run_id=uuid4(),
        uploaded_file_id=existing_file.id,
        source_type="csv_upload",
        source_name="race.csv",
        checksum=checksum,
    )
    db = _FakeDB(objects={(UploadedFileModel, existing_file.id): existing_file})

    pre_result = {
        "success": True,
        "raw_records": [],
        "metadata": {
            "total_rows": 2,
            "original_columns": ["Time (h)", "OD 600"],
            "variables": [
                {
                    "column_name": "OD 600",
                    "unit": None,
                    "point_count": 2,
                    "time_range": [0.0, 1.0],
                }
            ],
        },
    }
    initial_run = Run(
        id=existing_data_source.run_id,
        name="Race Run",
        status="completed",
        timezone=None,
        data_revision=0,
    )
    refreshed_run = Run(
        id=existing_data_source.run_id,
        name="Race Run",
        status="completed",
        timezone=None,
        data_revision=0,
    )
    run_calls = {"count": 0}
    duplicate_calls = {"count": 0}

    def fake_get_run(db, run_id: str):
        run_calls["count"] += 1
        assert run_id == str(existing_data_source.run_id)
        return initial_run if run_calls["count"] == 1 else refreshed_run

    def fake_find_duplicate(db, run_id: str, found_checksum: str):
        duplicate_calls["count"] += 1
        assert run_id == str(existing_data_source.run_id)
        assert found_checksum == checksum
        if duplicate_calls["count"] == 1:
            return None
        return existing_data_source

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", fake_get_run)
    monkeypatch.setattr(
        upload_endpoint,
        "_resolve_effective_timezone",
        lambda db, requested_timezone, run: "America/Chicago",
    )
    monkeypatch.setattr(upload_endpoint, "_find_duplicate_datasource", fake_find_duplicate)
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda self, file_path: pre_result,
    )
    monkeypatch.setattr(
        upload_endpoint,
        "_resolve_resolution_status",
        lambda pre_result, db: ResolutionStatus(),
    )
    monkeypatch.setattr(
        upload_endpoint,
        "_attach_to_existing_run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            IntegrityError(
                "INSERT INTO data_sources ...",
                {},
                Exception("ix_data_sources_run_id_checksum"),
            )
        ),
    )

    handler = inspect.unwrap(upload_endpoint.upload_file)
    response = Response()
    payload = handler(
        request=SimpleNamespace(),
        response=response,
        file=upload,
        run_id=str(existing_data_source.run_id),
        force_reprocess=False,
        timezone="America/Chicago",
        actor="test-actor",
        db=db,
    )

    assert response.status_code == 200
    assert payload.is_duplicate is True
    assert payload.data_source_id == str(existing_data_source.id)
    assert payload.file_id == str(existing_file.id)
    assert db.rolled_back is True
    assert db.committed is True
    assert refreshed_run.timezone == "America/Chicago"


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_detail"),
    [
        (ValueError("cannot determine file path"), 422, "Cannot reprocess existing data source"),
        (
            FileNotFoundError("missing.csv"),
            404,
            {
                "code": "source_file_missing",
                "message": "Cannot reprocess missing source file",
                "file_path": "missing.csv",
            },
        ),
        (
            IntegrityError("UPDATE ingestion_jobs ...", {}, Exception("constraint")),
            409,
            "integrity conflict",
        ),
        (RuntimeError("pipeline blew up"), 500, "Unexpected ingestion pipeline error"),
    ],
)
def test_force_reprocess_maps_expected_exceptions(
    monkeypatch, tmp_path, exc, expected_status, expected_detail
):
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    upload = UploadFile(
        filename="reprocess.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    existing_file = UploadedFileModel(
        id=uuid4(),
        filename="reprocess.csv",
        status="completed",
        upload_metadata={},
    )
    existing_run = Run(id=uuid4(), name="Reprocess Run", status="completed", timezone="UTC")
    existing_data_source = DataSource(
        id=uuid4(),
        run_id=existing_run.id,
        uploaded_file_id=existing_file.id,
        source_type="csv_upload",
        source_name="reprocess.csv",
        checksum=hashlib.sha256(content).hexdigest(),
    )
    db = _FakeDB(objects={(UploadedFileModel, existing_file.id): existing_file})

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", lambda db, run_id: existing_run)
    monkeypatch.setattr(
        upload_endpoint,
        "_resolve_effective_timezone",
        lambda db, requested_timezone, run: "UTC",
    )
    monkeypatch.setattr(
        upload_endpoint,
        "_find_duplicate_datasource",
        lambda db, run_id, checksum: existing_data_source,
    )

    class _FailingPipeline:
        def __init__(self, db):
            self.db = db

        def reprocess(self, **kwargs):
            raise exc

    monkeypatch.setattr(upload_endpoint, "IngestionPipeline", _FailingPipeline)
    logged_messages = []
    monkeypatch.setattr(
        upload_endpoint.logger,
        "exception",
        lambda message, data_source_id: logged_messages.append((message, data_source_id)),
    )

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=str(existing_run.id),
            force_reprocess=True,
            timezone="UTC",
            actor="test-actor",
            db=db,
        )

    assert caught.value.status_code == expected_status
    if isinstance(expected_detail, dict):
        assert caught.value.detail == {
            **expected_detail,
            "data_source_id": str(existing_data_source.id),
        }
    else:
        assert expected_detail in caught.value.detail
    assert db.rolled_back is True
    assert db.committed is True
    if expected_status == 500:
        assert logged_messages == [
            ("Unexpected error reprocessing data source %s", existing_data_source.id)
        ]
    else:
        assert logged_messages == []


def test_upload_logs_pipeline_run_exception(monkeypatch, tmp_path):
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    upload = UploadFile(
        filename="pipeline-error.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()
    pre_result = {
        "success": True,
        "raw_records": [],
        "metadata": {
            "total_rows": 2,
            "original_columns": ["Time (h)", "OD 600"],
            "variables": [
                {
                    "column_name": "OD 600",
                    "unit": None,
                    "point_count": 2,
                    "time_range": [0.0, 1.0],
                }
            ],
        },
    }

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda self, file_path: pre_result,
    )
    monkeypatch.setattr(
        upload_endpoint,
        "_resolve_resolution_status",
        lambda pre_result, db: ResolutionStatus(),
    )

    class _FailingPipeline:
        def __init__(self, db):
            self.db = db

        def run(self, **kwargs):
            raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(upload_endpoint, "IngestionPipeline", _FailingPipeline)
    logged_messages = []
    monkeypatch.setattr(
        upload_endpoint.logger,
        "exception",
        lambda message, data_source_id: logged_messages.append((message, data_source_id)),
    )

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            actor="test-actor",
            db=db,
        )

    data_source = next(obj for obj in db._added if isinstance(obj, DataSource))
    assert caught.value.status_code == 500
    assert caught.value.detail == "Ingestion pipeline failed: pipeline exploded"
    assert logged_messages == [("Ingestion pipeline failed for data source %s", data_source.id)]
    assert db.rolled_back is True


def test_upload_assay_kind_routes_to_assay_ingestion(monkeypatch, tmp_path):
    content = b"sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    upload = UploadFile(
        filename="assay.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(
        upload_endpoint,
        "summarize_assay_csv",
        lambda file_path: {
            "total_rows": 1,
            "original_columns": ["sample_code", "sample_time_hours", "analyte", "value", "unit"],
            "sample_count": 1,
            "result_count": 1,
        },
    )
    # The time-series parser must never run for an assay upload.
    monkeypatch.setattr(
        upload_endpoint.CSVProcessor,
        "parse_to_raw",
        lambda self, file_path: (_ for _ in ()).throw(
            AssertionError("parse_to_raw must not be called for assay uploads")
        ),
    )

    recorded: dict = {}

    def fake_enqueue_assay(
        db,
        *,
        file_path,
        data_source_id,
        run_id,
        timezone_name,
        actor,
        workspace_id,
    ):
        recorded["file_path"] = file_path
        recorded["run_id"] = run_id
        recorded["workspace_id"] = workspace_id
        job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source_id,
            status="pending",
            step_details={},
        )
        db.add(job)
        return job

    def fail_enqueue_timeseries(*args, **kwargs):
        raise AssertionError("timeseries enqueue must not be called for assay uploads")

    monkeypatch.setattr(upload_endpoint, "enqueue_assay_ingestion_job", fake_enqueue_assay)
    monkeypatch.setattr(upload_endpoint, "enqueue_ingestion_job", fail_enqueue_timeseries)

    class _FakeWorker:
        def __init__(self, db, pipeline_cls=None):
            self.db = db

        def run_job(self, job, **kwargs):
            job.status = "completed"
            return job

    monkeypatch.setattr(upload_endpoint, "IngestionWorker", _FakeWorker)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    response = handler(
        request=SimpleNamespace(),
        response=Response(),
        file=upload,
        run_id=None,
        force_reprocess=False,
        timezone="UTC",
        file_kind="assay",
        actor=make_principal(),
        db=db,
    )

    assert response.status == "completed"
    assert response.rows_processed == 1
    assert response.resolution_status.fallback == []
    assert response.time_ranges == {}
    assert recorded["file_path"].endswith("assay.csv")
    assert db.committed is True

    db_file = next(obj for obj in db._added if isinstance(obj, UploadedFileModel))
    assert db_file.upload_metadata["file_kind"] == "assay"
    assert db_file.upload_metadata["assay_summary"] == {"sample_count": 1, "result_count": 1}


def test_upload_assay_row_resolution_error_returns_422(monkeypatch, tmp_path):
    content = b"sample_code,sample_time_hours,analyte,value,unit\nS-1,8,missing,4.2,g/L\n"
    upload = UploadFile(
        filename="assay.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(
        upload_endpoint,
        "summarize_assay_csv",
        lambda file_path: {
            "total_rows": 1,
            "original_columns": ["sample_code", "sample_time_hours", "analyte", "value", "unit"],
            "sample_count": 1,
            "result_count": 1,
        },
    )

    def fake_enqueue_assay(db, **kwargs):
        job = IngestionJob(
            id=uuid4(),
            data_source_id=kwargs["data_source_id"],
            status="pending",
            step_details={},
        )
        db.add(job)
        return job

    class _FailingWorker:
        def __init__(self, db, pipeline_cls=None):
            self.db = db

        def run_job(self, job, **kwargs):
            raise AssayRowResolutionError("Row 2: unknown analyte code 'missing'")

    monkeypatch.setattr(upload_endpoint, "enqueue_assay_ingestion_job", fake_enqueue_assay)
    monkeypatch.setattr(upload_endpoint, "IngestionWorker", _FailingWorker)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            file_kind="assay",
            actor=make_principal(),
            db=db,
        )

    assert caught.value.status_code == 422
    assert caught.value.detail == "Row 2: unknown analyte code 'missing'"


def test_upload_assay_kind_invalid_csv_returns_400(monkeypatch, tmp_path):
    content = b"sample_code,value\nS-1,4.2\n"
    upload = UploadFile(
        filename="assay-bad.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)

    def raise_assay_error(file_path):
        raise upload_endpoint.AssayCSVError("missing required columns: ['analyte', 'unit']")

    monkeypatch.setattr(upload_endpoint, "summarize_assay_csv", raise_assay_error)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            file_kind="assay",
            actor=make_principal(),
            db=db,
        )

    assert caught.value.status_code == 400
    assert "Failed to process assay CSV" in caught.value.detail
    assert list(tmp_path.rglob("*")) == []
    assert db._added == []
    assert db.rolled_back is True


def test_upload_assay_conflicting_sample_metadata_returns_400(monkeypatch, tmp_path):
    """Assay prevalidation should reject conflicts before creating upload artifacts."""
    content = (
        b"sample_code,sample_name,sample_time_hours,analyte,value,unit\n"
        b"S-1,Alpha,8,glucose,4.2,g/L\n"
        b"S-1,Beta,8,lactate,1.1,g/L\n"
    )
    upload = UploadFile(
        filename="assay-conflict.csv",
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )
    db = _FakeDB()

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            response=Response(),
            file=upload,
            run_id=None,
            force_reprocess=False,
            timezone="UTC",
            file_kind="assay",
            actor=make_principal(),
            db=db,
        )

    assert caught.value.status_code == 400
    assert "conflicting sample_name" in caught.value.detail
    assert "row 2" in caught.value.detail
    assert "row 3" in caught.value.detail
    assert db._added == []
    assert db.committed is False
    assert db.rolled_back is True
    assert list(tmp_path.rglob("*")) == []
