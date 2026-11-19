"""A column that mixes naive and explicit-offset timestamps is stored as one channel."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
)
from app.services.channel_series import read_channel_series
from app.services.measurement_channels import write_generation_channels
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    keyed,
    prepare_ingest_env,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

NAIVE_FIRST = (
    "Timestamp,Glucose (g/L)\n"
    "2025-01-15T08:00:00,0.1\n"
    "2025-01-15T10:00:00+02:00,0.2\n"
    "2025-01-15T10:00:00,0.3\n"
    "2025-01-15T12:30:00+02:00,0.4\n"
)
OFFSET_FIRST = (
    "Timestamp,Glucose (g/L)\n"
    "2025-01-15T10:00:00+02:00,0.2\n"
    "2025-01-15T08:00:00,0.1\n"
    "2025-01-15T12:30:00+02:00,0.4\n"
    "2025-01-15T10:00:00,0.3\n"
)
OFFSET_ONLY = (
    "Timestamp,Glucose (g/L)\n2025-01-15T10:00:00+02:00,0.2\n2025-01-15T06:30:00-04:00,0.4\n"
)
INSTANT_OF = {
    0.1: datetime(2025, 1, 15, 7, tzinfo=UTC),
    0.2: datetime(2025, 1, 15, 8, tzinfo=UTC),
    0.3: datetime(2025, 1, 15, 9, tzinfo=UTC),
    0.4: datetime(2025, 1, 15, 10, 30, tzinfo=UTC),
}


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


@pytest.fixture
def actor(principal_factory):
    return principal_factory("viewer", workspace_id=INGEST_WORKSPACE_ID)


def _ingest_in_berlin(client, api_key, content: str) -> tuple[str, dict]:
    run_id = create_run("mixed timestamps")
    response = client.post(
        "/api/upload",
        data={"timezone": "Europe/Berlin", "run_id": run_id},
        files={"file": ("mixed.csv", io.BytesIO(content.encode()), "text/csv")},
        headers=keyed({"X-Api-Key": api_key}),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    detail = client.get(
        f"/api/ingestions/{response.json()['job_id']}", headers={"X-Api-Key": api_key}
    )
    assert detail.status_code == 200, detail.text
    return run_id, detail.json()


def _series_instants(actor, run_id: str) -> dict[float, datetime]:
    with SessionLocal() as db:
        read = read_channel_series(
            db, actor, run_ids=[run_id], qualities=["good", "suspect", "bad", "unknown"]
        )
    (series,) = read.series
    return {
        point.value: point.ts_utc for point in map(series.points.point, range(len(series.points)))
    }


def _channel_zones(job_id: str) -> list[str | None]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(MeasurementChannel.timezone).where(
                    MeasurementChannel.ingestion_job_id == UUID(job_id)
                )
            )
        )


@pytest.mark.parametrize(
    "content", [NAIVE_FIRST, OFFSET_FIRST], ids=["naive-first", "offset-first"]
)
def test_a_mixed_column_reads_every_point_at_its_instant(client, api_key, actor, content):
    run_id, detail = _ingest_in_berlin(client, api_key, content)

    assert detail["status"] == "completed", detail
    assert _series_instants(actor, run_id) == INSTANT_OF
    assert _channel_zones(detail["id"]) == ["Europe/Berlin"]


def test_a_column_of_offsets_only_names_no_zone(client, api_key, actor):
    run_id, detail = _ingest_in_berlin(client, api_key, OFFSET_ONLY)

    assert detail["status"] == "completed", detail
    assert _series_instants(actor, run_id) == {0.2: INSTANT_OF[0.2], 0.4: INSTANT_OF[0.4]}
    assert _channel_zones(detail["id"]) == [None]


def test_points_placed_in_two_zones_are_refused(client, api_key):
    _run_id, detail = _ingest_in_berlin(client, api_key, NAIVE_FIRST)
    job_id = UUID(detail["id"])

    with SessionLocal() as db:
        curated = db.scalars(
            select(Measurement).where(Measurement.ingestion_job_id == job_id)
        ).all()
        normalized = db.scalars(
            select(MeasurementNormalized).where(MeasurementNormalized.job_id == job_id)
        ).all()
        next(point for point in curated if point.timezone is not None).timezone = "America/New_York"

        with pytest.raises(ValueError, match="varies in timezone"):
            write_generation_channels(db, uuid4(), curated, normalized)
        db.rollback()
