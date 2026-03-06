"""Regression tests for upload endpoint file cleanup on failure."""

import io
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile

from app.api.endpoints import upload


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *args, **kwargs):  # noqa: ARG002
        return self

    def first(self):
        return self._result


class _FakeSession:
    def __init__(self):
        self._pending: list[object] = []
        self.rollback_called = False
        self.commit_called = False

    def query(self, model):  # noqa: ARG002
        return _FakeQuery(None)

    def add(self, obj):
        self._pending.append(obj)

    def flush(self):
        for obj in self._pending:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    def rollback(self):
        self.rollback_called = True

    def commit(self):
        self.commit_called = True


def _build_upload_file(filename: str, content: bytes) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        size=len(content),
    )


def _handler():
    return getattr(upload.upload_file, "__wrapped__", upload.upload_file)


@pytest.mark.asyncio
async def test_upload_validation_failure_cleans_up_temp_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    db = _FakeSession()
    monkeypatch.setattr(upload, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(upload, "_validate_mime_type", lambda file: None)

    def fake_parse_to_raw(self, file_path: str) -> dict[str, object]:  # noqa: ARG001
        return {"success": False, "error": "invalid csv", "metadata": {}}

    monkeypatch.setattr(upload.CSVProcessor, "parse_to_raw", fake_parse_to_raw)

    with pytest.raises(HTTPException, match="Failed to process CSV: invalid csv") as exc_info:
        await _handler()(
            request=MagicMock(),
            file=_build_upload_file("invalid.csv", b"Time (h),Value\n0,1\n"),
            timezone=None,
            actor="api_key:test",
            db=db,
        )

    assert exc_info.value.status_code == 400
    assert db.rollback_called is True
    assert db.commit_called is False
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_upload_pipeline_failure_rolls_back_and_cleans_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    db = _FakeSession()
    monkeypatch.setattr(upload, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(upload, "_validate_mime_type", lambda file: None)

    def fake_run(self, **kwargs):  # noqa: ARG001
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(upload.IngestionPipeline, "run", fake_run)

    with pytest.raises(
        HTTPException,
        match="Ingestion pipeline failed: pipeline exploded",
    ) as exc_info:
        await _handler()(
            request=MagicMock(),
            file=_build_upload_file(
                "pipeline-failure.csv",
                b"Time (h),Glucose (g/L)\n0,1.0\n1,2.0\n",
            ),
            timezone=None,
            actor="api_key:test",
            db=db,
        )

    assert exc_info.value.status_code == 500
    assert db.rollback_called is True
    assert db.commit_called is False
    assert list(tmp_path.iterdir()) == []
