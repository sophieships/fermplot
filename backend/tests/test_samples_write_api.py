"""Tests for sample and offline assay single-record write API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
import pytest

from app.core.auth import require_auth
from app.db.database import get_db
from app.main import app
from app.models.domain import AssayResult, MeasurementType, Run, Sample, Unit
from app.schemas.auth import Principal
from app.services.run_data_revisions import RunDataRevision


@pytest.fixture(autouse=True)
def _revision_bump(monkeypatch):
    calls = []

    def fake_bump(db, *, workspace_id, run_ids):
        ids = list(run_ids)
        calls.append((workspace_id, ids))
        return (RunDataRevision(run_id=ids[0], data_revision=len(calls)),)

    monkeypatch.setattr(
        "app.api.endpoints.samples.bump_run_data_revisions",
        fake_bump,
    )
    return calls


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
    )


class FakeResolveQuery:
    """Chainable query double that resolves a single preset row."""

    def __init__(self, model, db):
        self.model = model
        self.db = db

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        if self.model is MeasurementType:
            return self.db.metric
        if self.model is Unit:
            return self.db.unit
        return None


class FakeWriteDB:
    """DB double that records inserts, audit writes, and commit/rollback."""

    def __init__(self, run=None, sample=None, metric=None, unit=None, flush_error=None):
        self.run = run
        self.sample = sample
        self.metric = metric
        self.unit = unit
        self.flush_error = flush_error
        self.added = []
        self.committed = False
        self.rolled_back = False
        self.audit_target_types = []

    def get(self, model, object_id):
        if model is Run and self.run is not None and object_id == self.run.id:
            return self.run
        if model is Sample and self.sample is not None and object_id == self.sample.id:
            return self.sample
        if model is Unit and self.unit is not None and object_id == self.unit.id:
            return self.unit
        return None

    def query(self, model):
        return FakeResolveQuery(model, self)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        if self.flush_error is not None:
            raise self.flush_error
        now = datetime.now(timezone.utc)
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()
            if getattr(obj, "created_at", None) is None:
                obj.created_at = now
            if getattr(obj, "updated_at", None) is None:
                obj.updated_at = now

    def execute(self, stmt):
        params = stmt.compile(dialect=postgresql.dialect()).params
        self.audit_target_types.append(params.get("target_type"))

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _client(db):
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_create_run_sample_persists_and_audits(_revision_bump):
    """Creating a sample should return the row and stage a sample audit event."""
    run = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    db = FakeWriteDB(run=run)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/runs/{run.id}/samples",
                json={
                    "sample_code": "S-100",
                    "sample_name": "Feed sample",
                    "sample_time_hours": 8.0,
                    "phase_label": "feed",
                    "metadata": {"vessel": "A1"},
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["sample_code"] == "S-100"
    assert body["time_source"] == "manual"
    assert body["phase_label"] == "feed"
    assert body["metadata"] == {"vessel": "A1"}
    assert body["data_revision"] == "1"
    assert _revision_bump == [(run.workspace_id, [run.id])]
    assert db.committed is True
    assert db.audit_target_types == ["sample"]
    assert isinstance(db.added[0], Sample)


def test_create_run_sample_404_for_missing_run():
    """Sample create should 404 when the parent run does not exist."""
    db = FakeWriteDB(run=None)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/runs/{uuid4()}/samples",
                json={"sample_code": "S-1", "sample_time_hours": 1.0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert db.committed is False


def test_create_run_sample_422_without_time_anchor():
    """Sample create should reject a payload lacking any time anchor."""
    run = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    db = FakeWriteDB(run=run)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/runs/{run.id}/samples",
                json={"sample_code": "S-1"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_create_run_sample_409_on_duplicate_code():
    """A duplicate sample_code within a run should map to 409, not a 500."""
    run = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    duplicate = IntegrityError("INSERT", {}, Exception("uq_samples_run_code"))
    db = FakeWriteDB(run=run, flush_error=duplicate)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/runs/{run.id}/samples",
                json={"sample_code": "S-1", "sample_time_hours": 1.0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert db.committed is False
    assert db.rolled_back is True


def _assay_fixture():
    run = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    sample = SimpleNamespace(id=uuid4(), run_id=run.id)
    metric = SimpleNamespace(
        id=uuid4(), code="glucose", name="Glucose concentration", current_version=3
    )
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    return run, sample, metric, unit


def test_create_assay_result_round_trips_method_prep_dilution():
    """Method, preparation, and dilution metadata must round-trip write to read."""
    run, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(run=run, sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 4.2,
                    "method": "HPLC",
                    "preparation": "filtered supernatant",
                    "dilution_factor": 5.0,
                    "note": "diluted before assay",
                    "metadata": {"instrument": "hplc-01"},
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["metric_code"] == "glucose"
    assert body["measurement_type_version"] == 3
    assert body["unit_symbol"] == "g/L"
    assert body["method"] == "HPLC"
    assert body["preparation"] == "filtered supernatant"
    assert body["dilution_factor"] == 5.0
    assert body["value_numeric"] == 4.2
    assert body["metadata"] == {"instrument": "hplc-01", "note": "diluted before assay"}
    assert db.committed is True
    assert db.audit_target_types == ["assay_result"]
    assert isinstance(db.added[0], AssayResult)


def test_create_assay_result_404_for_missing_sample():
    """Assay result create should 404 when the sample does not exist."""
    _, _, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=None, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{uuid4()}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 1.0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert db.committed is False


def test_create_assay_result_422_for_unknown_metric():
    """Assay result create should 422 when the analyte is not in the registry."""
    run, sample, _, unit = _assay_fixture()
    db = FakeWriteDB(run=run, sample=sample, metric=None, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "not_a_metric",
                    "unit_symbol": "g/L",
                    "value_numeric": 1.0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert db.committed is False


def test_create_assay_result_422_for_unknown_unit():
    """Assay result create should 422 when the unit cannot be resolved."""
    run, sample, metric, _ = _assay_fixture()
    db = FakeWriteDB(run=run, sample=sample, metric=metric, unit=None)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "unknown",
                    "value_numeric": 1.0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert db.committed is False


def test_create_assay_result_resolves_unit_by_id():
    """Assay result create should accept a unit selected by unit_id."""
    run, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(run=run, sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_id": str(unit.id),
                    "value_numeric": 2.0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    assert response.json()["unit_symbol"] == "g/L"
    assert db.audit_target_types == ["assay_result"]


def test_create_assay_result_422_requires_single_value():
    """Assay result create should reject payloads with more than one value field."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 1.0,
                    "value_text": "also set",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_create_assay_result_422_without_value_field():
    """Assay result create should reject payloads with no value field."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={"measurement_type_code": "glucose", "unit_symbol": "g/L"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_create_assay_result_422_when_both_unit_selectors():
    """Assay result create should reject payloads providing both unit selectors."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_id": str(unit.id),
                    "unit_symbol": "g/L",
                    "value_numeric": 1.0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_create_assay_result_422_when_no_unit_selector():
    """Assay result create should reject payloads providing no unit selector."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                json={"measurement_type_code": "glucose", "value_numeric": 1.0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


# JSON literals a real client can send that decode to a non-finite float: `1e999` is
# valid JSON syntax that overflows, and Python's decoder also accepts the `NaN` and
# `Infinity` extensions. httpx refuses to encode `float("inf")`, so these are sent as
# raw request bodies.
_JSON_HEADERS = {"content-type": "application/json"}


def test_create_run_sample_422_for_non_finite_time():
    """Manual entry must not be a way to put an infinity on the run timeline (#649)."""
    run = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    db = FakeWriteDB(run=run)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/runs/{run.id}/samples",
                content='{"sample_code": "S-1", "sample_time_hours": 1e999}',
                headers=_JSON_HEADERS,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    # The 422 echoes the rejected input, and JSON cannot carry an infinity: without a
    # text form here the error response itself would fail to serialize.
    assert response.json()["detail"][0]["input"] == "inf"


@pytest.mark.parametrize("bad", ["1e999", "-1e999", "NaN", "Infinity"])
def test_create_assay_result_422_for_non_finite_value(bad):
    """A manual assay value must satisfy the same finiteness rule as an ingested one."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                content=(
                    '{"measurement_type_code": "glucose", "unit_symbol": "g/L", '
                    f'"value_numeric": {bad}}}'
                ),
                headers=_JSON_HEADERS,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_create_assay_result_422_for_infinite_dilution():
    """`gt=0` passes infinity, so the dilution factor needs its own finiteness rule."""
    _, sample, metric, unit = _assay_fixture()
    db = FakeWriteDB(sample=sample, metric=metric, unit=unit)
    try:
        with _client(db) as client:
            response = client.post(
                f"/api/samples/{sample.id}/assay-results",
                content=(
                    '{"measurement_type_code": "glucose", "unit_symbol": "g/L", '
                    '"value_numeric": 1.0, "dilution_factor": 1e999}'
                ),
                headers=_JSON_HEADERS,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
