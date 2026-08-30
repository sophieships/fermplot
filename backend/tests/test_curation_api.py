"""Tests for curation correction API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from app.api.endpoints.curation import list_run_curation_actions
from app.core.auth import require_auth
from app.db.database import get_db
from app.main import app
from app.models.domain import CurationAction, Run
from app.schemas.auth import Principal
from app.schemas.curation import EditValueRequest
from app.services.curation_errors import CurationNotFoundError
from app.services.run_data_revisions import RunDataRevision


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="curator",
        principal_type="service",
        roles=["admin"],
    )


def _request(method: str = "GET", path: str = "/api/runs/run-1/curation-actions") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def _action(**overrides):
    workspace_id = uuid4()
    run_id = uuid4()
    values = {
        "id": uuid4(),
        "action_type": "mark_invalid",
        "status": "applied",
        "actor": "curator",
        "reason": "Bad probe",
        "note": None,
        "affected_measurement_ids": [str(uuid4())],
        "selection_query": None,
        "before_state": {"measurements": []},
        "after_state": {"measurements": []},
        "audit_target_metadata": {
            "measurement_count": 1,
            "changed_run_ids": [str(run_id)],
        },
        "workspace_id": workspace_id,
        "reversed_action_id": None,
        "reversed_by_action_id": None,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeCorrectionService:
    """Fake correction service that records calls from API endpoints."""

    instances = []

    def __init__(self, db, workspace_id=None):
        self.db = db
        self.workspace_id = workspace_id
        self.calls = []
        FakeCorrectionService.instances.append(self)

    def mark_invalid(self, measurement_ids, **kwargs):
        self.calls.append(("mark_invalid", list(measurement_ids), kwargs))
        return _action(
            action_type="mark_invalid",
            affected_measurement_ids=[str(measurement_ids[0])],
        )

    def mark_suspect(self, measurement_ids, **kwargs):
        self.calls.append(("mark_suspect", list(measurement_ids), kwargs))
        return _action(
            action_type="mark_suspect",
            affected_measurement_ids=[str(measurement_ids[0])],
        )

    def restore_quality(self, measurement_ids, **kwargs):
        self.calls.append(("restore_quality", list(measurement_ids), kwargs))
        return _action(
            action_type="restore_quality",
            affected_measurement_ids=[str(measurement_ids[0])],
        )

    def add_deviation_note(self, measurement_ids, **kwargs):
        self.calls.append(("add_deviation_note", list(measurement_ids), kwargs))
        return _action(
            action_type="add_deviation_note",
            note=kwargs["note"],
            affected_measurement_ids=[str(measurement_ids[0])],
        )

    def edit_value(self, measurement_id, **kwargs):
        self.calls.append(("edit_value", measurement_id, kwargs))
        return _action(
            action_type="edit_value",
            affected_measurement_ids=[str(measurement_id)],
        )

    def reverse_action(self, action_id, **kwargs):
        self.calls.append(("reverse_action", action_id, kwargs))
        return _action(
            action_type="reverse_action",
            affected_measurement_ids=[],
            reversed_action_id=action_id,
        )


@pytest.fixture
def curation_client(monkeypatch):
    FakeCorrectionService.instances = []
    db = MagicMock()
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(
        "app.api.endpoints.curation.CorrectionService",
        FakeCorrectionService,
    )
    revision_calls = []

    def fake_bump(db, *, workspace_id, run_ids):
        ids = list(run_ids)
        revision_calls.append((workspace_id, ids))
        return tuple(
            RunDataRevision(run_id=run_id, data_revision=index)
            for index, run_id in enumerate(ids, start=1)
        )

    monkeypatch.setattr(
        "app.api.endpoints.curation.bump_run_data_revisions",
        fake_bump,
    )
    db.revision_calls = revision_calls
    with TestClient(app) as client:
        yield client, db
    app.dependency_overrides.clear()


def test_mark_invalid_endpoint_calls_correction_service(curation_client):
    """Correction endpoints should delegate mutation to CorrectionService."""
    client, db = curation_client
    measurement_id = uuid4()

    response = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "measurement_ids": [str(measurement_id), str(measurement_id)],
            "reason": "Probe fouling",
            "selection_query": {"run_id": "run-1"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["action_type"] == "mark_invalid"
    assert body["status"] == "applied"
    assert body["affected_count"] == 1
    assert body["run_data_revisions"][0]["data_revision"] == "1"
    service = FakeCorrectionService.instances[0]
    call_name, measurement_ids, kwargs = service.calls[0]
    assert call_name == "mark_invalid"
    assert measurement_ids == [measurement_id]
    assert kwargs["ctx"].actor_name == "curator"
    assert kwargs["ctx"].source == "http"
    assert kwargs["reason"] == "Probe fouling"
    assert kwargs["selection_query"] == {"run_id": "run-1"}
    db.commit.assert_called_once()
    assert len(db.revision_calls) == 1


def test_edit_value_endpoint_requires_exactly_one_value(curation_client):
    """Edit value requests should reject ambiguous value payloads before service calls."""
    client, _ = curation_client
    measurement_id = uuid4()

    response = client.post(
        f"/api/curation/measurements/{measurement_id}/edit-value",
        json={
            "reason": "Ambiguous correction",
            "value_numeric": 1.0,
            "value_text": "one",
        },
    )

    assert response.status_code == 422
    assert FakeCorrectionService.instances == []


def test_reverse_endpoint_rolls_back_service_errors(curation_client, monkeypatch):
    """Service errors should roll back and surface as API errors."""
    client, db = curation_client

    def fail_reverse(self, action_id, **kwargs):
        raise CurationNotFoundError("CurationAction", str(action_id))

    monkeypatch.setattr(FakeCorrectionService, "reverse_action", fail_reverse)
    action_id = uuid4()
    response = client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "Undo"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"CurationAction {action_id} not found"
    db.rollback.assert_called_once()


def test_curation_routes_require_auth(client):
    """Curation endpoints should use the normal auth dependency."""
    response = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"measurement_ids": [str(uuid4())], "reason": "Review"},
    )

    assert response.status_code == 401


class FakeQuery:
    """Minimal query object for list endpoint tests."""

    def __init__(self, items):
        self.items = list(items)
        self.filters = []

    def filter(self, *args, **kwargs):
        self.filters.extend(args)
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, offset):
        self.items = self.items[offset:]
        return self

    def limit(self, limit):
        self.items = self.items[:limit]
        return self

    def count(self):
        return len(self.items)

    def all(self):
        return self.items


class FakeDB:
    """Minimal DB object for run curation action list tests."""

    def __init__(self, run_id, action):
        self.run_id = run_id
        self.workspace_id = uuid4()
        self.action = action
        self.action_query = FakeQuery([self.action])

    def get(self, model, identifier):
        if model is Run and identifier == self.run_id:
            return SimpleNamespace(
                id=self.run_id,
                workspace_id=self.workspace_id,
            )
        return None

    def query(self, model):
        if model is CurationAction:
            return self.action_query
        raise AssertionError(f"Unexpected query for {model!r}")


def test_list_run_curation_actions_returns_action_summaries():
    """Run-scoped curation list should return action status and affected counts."""
    run_id = uuid4()
    measurement_id = uuid4()
    action = _action(affected_measurement_ids=[str(measurement_id)])
    db = FakeDB(run_id, action)

    result = list_run_curation_actions(
        request=_request(path=f"/api/runs/{run_id}/curation-actions"),
        run_id=run_id,
        limit=50,
        offset=0,
        actor=_principal(),
        db=db,
    )

    assert result.run_id == run_id
    assert result.total == 1
    assert result.actions[0].id == action.id
    assert result.actions[0].affected_count == 1
    assert result.has_more is False
    assert len(db.action_query.filters) == 2


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_edit_value_request_rejects_non_finite_value(bad):
    """A curated value edit writes into the same column ingestion fills (#649)."""
    with pytest.raises(ValidationError, match="finite"):
        EditValueRequest(reason="calibration drift", value_numeric=bad)
