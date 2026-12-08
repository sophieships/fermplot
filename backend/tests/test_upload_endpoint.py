"""Unit coverage for the bounded, asynchronous upload request path."""

import hashlib
import inspect
import io
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import Headers, UploadFile

from app.api import upload_files, upload_options, upload_responses, upload_sources
from app.api.endpoints import upload as upload_endpoint
from app.core.csv_processor import CSVProcessor
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.bioprocess import ResolutionStatus
from app.services import upload_storage
from tests.db_doubles import FakeLookupDB

_LOOKUP_DB = FakeLookupDB()


def _upload(content: bytes, filename: str = "data.csv") -> UploadFile:
    return UploadFile(
        filename=filename,
        file=io.BytesIO(content),
        size=len(content),
        headers=Headers({"content-type": "text/csv"}),
    )


def _prepare(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(upload_endpoint, "validate_mime_type", lambda file, allowed: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(upload_files, "reserve_retained_upload", lambda *args, **kwargs: None)


def _call_upload(
    actor: Principal,
    upload: UploadFile,
    db: FakeLookupDB,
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
        source=(upload, None),
        run_id=run_id,
        force_reprocess=force_reprocess,
        timezone=timezone,
        file_kind=file_kind,
        ambr_options=None,
        layout=upload_options.UploadLayout(None, None),
        assay_reader=None,
        destination=None,
        key=str(uuid4()),
        if_match=None,
        actor=actor,
        db=db,
    )


def test_stream_upload_to_disk_writes_checksum():
    content = b"Time (h),OD 600\n0,0.1\n1,0.5\n"
    destination = io.BytesIO()
    checksum = upload_files.stream_upload_to_disk(
        _upload(content), destination, max_bytes=upload_storage.MAX_FILE_SIZE
    )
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
    assert upload_responses._build_time_ranges(result) == {
        "OD 600": [0.0, 24.0],
        "pH": [1.0, 20.0],
    }


def test_resolve_resolution_status_uses_preparsed_columns(monkeypatch):
    resolutions = {
        "OD 600": ("od600", "resolved", None),
        "X": ("x", "fallback", None),
        "Glucosee": ("glucose", "fuzzy", ["glucose"]),
    }
    monkeypatch.setattr(
        CSVProcessor,
        "resolve_variable",
        lambda self, column: resolutions[column],
    )
    status = upload_responses._resolve_resolution_status(
        {"metadata": {"variables": [{"column_name": name} for name in resolutions]}},
        _LOOKUP_DB,
    )
    assert status.resolved == ["OD 600"]
    assert status.fallback == ["X"]
    assert status.ambiguous["Glucosee"].model_dump() == {
        "selected": "glucose",
        "candidates": ["glucose"],
    }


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
    assert upload_sources.is_duplicate_checksum_integrity_error(error) is expected


def test_load_response_data_defaults_none_metadata():
    rows, columns, ranges, resolution = upload_responses._load_response_data(None, None, _LOOKUP_DB)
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
    assert upload_endpoint._resolve_effective_timezone(_LOOKUP_DB, requested, run) == expected


def test_upload_rejects_missing_filename(principal_factory):
    upload = _upload(b"Time (h),OD 600\n0,0.1\n")
    upload.filename = None
    with pytest.raises(HTTPException) as caught:
        _call_upload(principal_factory("technician"), upload, _LOOKUP_DB)
    assert caught.value.status_code == 400


def test_upload_maps_actor_resolution_error_to_http(monkeypatch, tmp_path, principal_factory):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        upload_endpoint,
        "resolve_audit_actor_name",
        lambda actor, context: (_ for _ in ()).throw(ValueError("missing display name")),
    )
    with pytest.raises(HTTPException) as caught:
        _call_upload(
            principal_factory("technician"), _upload(b"Time (h),OD 600\n0,0.1\n"), _LOOKUP_DB
        )
    assert caught.value.status_code == 401
    assert list(tmp_path.rglob("*")) == []


def test_upload_stream_ceiling_applies_without_size_hint():
    destination = io.BytesIO()
    with pytest.raises(HTTPException) as failure:
        upload_files.stream_upload_to_disk(_upload(b"12345"), destination, max_bytes=4)
    assert failure.value.status_code == 413
    assert destination.getvalue() == b""


def test_the_limits_name_the_station_and_each_reader_extensions(api_client, principal_factory):
    client = api_client(principal=principal_factory(), lifespan=False)

    limits = client.get("/api/upload/limits").json()

    assert limits["station_extensions"] == [".zip"]
    assert limits["assay_readers"] == [
        {"reader": "cedex_bio_ht", "extensions": [".txt"]},
        {"reader": "vi_cell_xr", "extensions": [".txt"]},
        {"reader": "nucleoview", "extensions": [".csv"]},
    ]
