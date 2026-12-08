"""Shared setup and request helpers for the source-file split suites."""

from dataclasses import replace
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.models.domain import (
    CommandReceipt,
    DataSource,
    IngestionJob,
    Run,
    SourceFileSplitSeries,
    UploadedFile,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker
from app.workers.job_loop import KindLoop
from app.workers.source_profile_tables import SOURCE_PROFILE_TABLES_KIND, run_attempt
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, document, value
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _stage, _upload_capacity

PROFILE = document(["Time (h)", "Well", "OD 600"], [HOURS, SERIES_KEY, value()])
SPLIT_MODELS = (UploadedFile, Run, DataSource, IngestionJob, SourceFileSplitSeries, CommandReceipt)


@pytest.fixture
def splitting(planning, monkeypatch, tmp_path):
    client, engine, _ = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _upload_capacity(engine, tmp_path)
    return client, engine


def _plate(wells, *, hours=3, bad=None) -> bytes:
    lines = ["Time (h),Well,OD 600"]
    for hour in range(hours):
        for index, well in enumerate(wells):
            reading = "x" if (well, hour) == bad else f"{0.1 + index / 100 + hour / 10:.3f}"
            lines.append(f"{hour},{well},{reading}")
    return ("\n".join(lines) + "\n").encode()


def _staged(client, content: bytes, headers=None, filename="plate.csv") -> str:
    response = _stage(client, headers or {}, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _split(client, staged_id, rows, *, key=None, etags=None, layout=None, headers=None):
    return client.post(
        f"/api/source-files/{staged_id}/split",
        headers=keyed(headers or {}, key),
        json={
            **({"layout_profile": PROFILE} if layout is None else layout),
            "timezone": "UTC",
            "rows": rows,
            "experiment_etags": etags or {},
        },
    )


def _counts(engine) -> tuple[int, ...]:
    with Session(engine) as db:
        return tuple(db.scalar(select(func.count()).select_from(model)) for model in SPLIT_MODELS)


def _drain(engine, jobs: int, *, refused: int = 0) -> None:
    raised = 0
    for _ in range(jobs):
        with Session(engine) as db:
            try:
                assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
            except CodedIngestionInputError:
                raised += 1
    assert raised == refused


def _approved_tables_loop(engine) -> KindLoop:
    url = engine.url.render_as_string(hide_password=False)
    kind = replace(SOURCE_PROFILE_TABLES_KIND, body=partial(run_attempt, database_url=url))
    return KindLoop(engine, kind)


def _drain_approved_tables(engine, jobs: int = 1) -> None:
    loop = _approved_tables_loop(engine)
    assert all(loop.run_once() for _ in range(jobs))
    assert not loop.run_once()


def _outcome(client, split_id) -> dict:
    response = client.get(f"/api/source-file-splits/{split_id}")
    assert response.status_code == 200, response.text
    return response.json()
