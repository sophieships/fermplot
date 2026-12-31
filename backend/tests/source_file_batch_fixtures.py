"""Staging, planning and running a batch of source files against a real database."""

import pytest
from sqlalchemy.orm import Session

from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _stage, _upload_capacity

OTHER_LAYOUT = b"Time (h),pH\n0,7.0\n1,7.1\n"


@pytest.fixture
def batching(source_preview_worker, planning, monkeypatch, tmp_path):
    client, engine, _ = planning
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _upload_capacity(engine, tmp_path)
    return client, engine


def _readings(first: float, *, bad: bool = False) -> bytes:
    second = "x" if bad else f"{first * 2:.2f}"
    return f"Time (h),OD 600\n0,{first:.2f}\n1,{second}\n".encode()


def _staged(client, content: bytes, filename: str) -> str:
    response = _stage(client, {}, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _revision(client) -> str:
    example = _staged(client, _readings(0.05), "example.csv")
    return _approved_revision(client, {}, example)[1]


def _plan(client, revision_id: str, rows: list[dict], *, key=None, etags=None):
    return client.post(
        "/api/source-file-batches",
        headers=keyed({}, key),
        json={
            "source_profile_revision_id": revision_id,
            "rows": rows,
            "experiment_etags": etags or {},
        },
    )


def _ingest(client, batch_id: str) -> dict:
    response = client.post(f"/api/source-file-batches/{batch_id}/ingest")
    assert response.status_code == 200, response.text
    return response.json()


def _drain(engine, jobs: int, *, refused: int = 0) -> None:
    raised = 0
    for _ in range(jobs):
        with Session(engine) as db:
            try:
                assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
            except CodedIngestionInputError:
                raised += 1
    assert raised == refused
