"""Tests for sample read API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import require_auth
from app.db.database import get_db
from app.main import app
from app.models.domain import Run, Sample
from app.schemas.auth import Principal


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
    )


class FakeSampleQuery:
    """Minimal chainable query object for sample list endpoints."""

    def __init__(self, samples):
        self.samples = samples
        self._offset = 0
        self._limit = len(samples)

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, offset):
        self._offset = offset
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def count(self):
        return len(self.samples)

    def all(self):
        return self.samples[self._offset : self._offset + self._limit]


class FakeSampleDB:
    """Fake DB session for sample route tests."""

    def __init__(self, run, samples):
        self.run = run
        self.samples = samples

    def get(self, model, object_id):
        if model is Run and object_id == self.run.id:
            return self.run
        if model is Sample:
            return next((sample for sample in self.samples if sample.id == object_id), None)
        return None

    def query(self, *models):
        return FakeSampleQuery(self.samples)


def _sample(**overrides):
    now = datetime.now(timezone.utc)
    values = {
        "id": uuid4(),
        "run_id": uuid4(),
        "data_source_id": uuid4(),
        "sample_code": "S-001",
        "sample_name": "Feed sample 1",
        "sample_time_hours": 12.5,
        "sample_ts_utc": now,
        "sample_ts_raw": "2026-05-10 12:30",
        "timezone": "UTC",
        "time_source": "lims",
        "source_type": "lims",
        "run_event_id": uuid4(),
        "phase_label": "feed",
        "sample_metadata": {"vessel": "A1"},
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_list_run_samples_returns_time_source_and_phase():
    """Run sample endpoint should expose sample identity and provenance."""
    run = SimpleNamespace(id=uuid4())
    sample = _sample(run_id=run.id)
    db = FakeSampleDB(run, [sample])
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/runs/{run.id}/samples")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["samples"][0]["sample_code"] == "S-001"
    assert body["samples"][0]["time_source"] == "lims"
    assert body["samples"][0]["phase_label"] == "feed"
    assert body["samples"][0]["metadata"] == {"vessel": "A1"}


def test_list_run_samples_cursor_returns_stable_next_id():
    """Cursor mode should page by immutable IDs without offset shifting."""
    run = SimpleNamespace(id=uuid4())
    first = _sample(run_id=run.id, sample_code="S-001")
    second = _sample(run_id=run.id, sample_code="S-002")
    db = FakeSampleDB(run, [first, second])
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/runs/{run.id}/samples",
                params={"cursor": "true", "limit": 1},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert [sample["id"] for sample in body["samples"]] == [str(first.id)]
    assert body["total"] == 2
    assert body["has_more"] is True
    assert body["next_cursor"] == str(first.id)
    assert body["offset"] == 0


def test_get_sample_returns_one_sample():
    """Sample detail endpoint should return one sample by id."""
    run = SimpleNamespace(id=uuid4())
    sample = _sample(run_id=run.id)
    db = FakeSampleDB(run, [sample])
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/samples/{sample.id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["id"] == str(sample.id)


def test_list_run_samples_404s_for_missing_run():
    """Run-scoped sample list should report missing runs."""
    run = SimpleNamespace(id=uuid4())
    db = FakeSampleDB(run, [])
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/runs/{uuid4()}/samples")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
