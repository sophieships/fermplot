import hashlib
import inspect
import io
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import Response
from starlette.datastructures import Headers, UploadFile

from app.api.endpoints import upload as upload_endpoint
from app.models.domain import DataSource, UploadedFile as UploadedFileModel
from app.schemas.auth import Principal
from app.schemas.bioprocess import ResolutionStatus


class _FakeQuery:
    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return []

    def first(self):
        return None


class _FakeDB:
    def __init__(self):
        self._added = []
        self.committed = False
        self.rolled_back = False

    def query(self, model):
        return _FakeQuery()

    def add(self, obj):
        self._added.append(obj)

    def flush(self):
        for obj in self._added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()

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


@pytest.mark.asyncio
async def test_upload_success_persists_durable_file_and_stores_path(
    monkeypatch, tmp_path
):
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
            return SimpleNamespace(id=uuid4())

    monkeypatch.setattr(upload_endpoint, "IngestionPipeline", _FakePipeline)

    cleanup_calls = []
    original_cleanup = upload_endpoint._cleanup_upload_file

    def track_cleanup(path):
        if path is not None:
            cleanup_calls.append(path)
        original_cleanup(path)

    monkeypatch.setattr(upload_endpoint, "_cleanup_upload_file", track_cleanup)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    response = await handler(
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
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
        if path.is_file()
    ) == [f"{data_source.id}/success.csv"]
