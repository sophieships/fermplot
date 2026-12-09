"""Tests for curation correction API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.api.endpoints.curation import list_run_curation_actions
from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import (
    CommandReceipt,
    CurationAction,
    CurationReplayOutcome,
    Run,
)
from app.schemas.curation import EditValueRequest, PointAddress
from app.schemas.data_revision import RunDataRevision
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
)
from app.services.curation_target_identity import SourceCell, cell_target_identities
from tests.db_doubles import FakeQuery
from tests.identity_doubles import FakeQuery as FilteringQuery
from tests.unit_resolution_support import (
    create_run,
    ingest,
    ingest_session,
    keyed,
    prepare_ingest_env,
)


def _cell() -> SourceCell:
    return SourceCell(uuid4(), "Glucose (g/L)", 0)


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
        "target_identity": cell_target_identities([_cell()]),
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

    instances: ClassVar[list] = []

    def __init__(self, db, workspace_id=None):
        self.db = db
        self.workspace_id = workspace_id
        self.calls = []
        FakeCorrectionService.instances.append(self)

    def mark_invalid(self, cells, **kwargs):
        self.calls.append(("mark_invalid", list(cells), kwargs))
        return _action(action_type="mark_invalid")

    def mark_suspect(self, cells, **kwargs):
        self.calls.append(("mark_suspect", list(cells), kwargs))
        return _action(action_type="mark_suspect")

    def restore_quality(self, cells, **kwargs):
        self.calls.append(("restore_quality", list(cells), kwargs))
        return _action(action_type="restore_quality")

    def add_deviation_note(self, cells, **kwargs):
        self.calls.append(("add_deviation_note", list(cells), kwargs))
        return _action(action_type="add_deviation_note", note=kwargs["note"])

    def edit_value(self, cell, **kwargs):
        self.calls.append(("edit_value", cell, kwargs))
        return _action(action_type="edit_value")

    def load_action(self, action_id):
        return _action(id=action_id)

    def reverse_action(self, action_id, **kwargs):
        self.calls.append(("reverse_action", action_id, kwargs))
        return _action(
            action_type="reverse_action",
            target_identity=None,
            reversed_action_id=action_id,
        )


@pytest.fixture
def fake_curation(monkeypatch):
    FakeCorrectionService.instances = []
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
        "app.api.curation_responses.bump_run_data_revisions",
        fake_bump,
    )
    return revision_calls


@pytest.fixture
def curation_client(fake_curation, api_client, principal_factory):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    db.revision_calls = fake_curation
    actor = principal_factory("scientist", display_name="curator")
    return api_client(principal=actor, authorization=actor, db=db), db


@pytest.fixture
def scoped_curation_client(requires_postgres, client, fake_curation, monkeypatch):
    actor_name = "Curation scientist"
    auth = ingest_session("scientist", name=actor_name)
    return client, {"Authorization": auth}, fake_curation, actor_name


@pytest.mark.integration
def test_mark_invalid_endpoint_calls_correction_service(scoped_curation_client):
    client, headers, revision_calls, actor_name = scoped_curation_client
    cell = _cell()
    point = {
        "data_source_id": str(cell.data_source_id),
        "column_name": cell.column_name,
        "row_index": cell.row_index,
    }

    response = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [point, point],
            "reason": "Probe fouling",
            "selection_query": {"run_id": "run-1"},
        },
        headers=keyed(headers),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["action_type"] == "mark_invalid"
    assert body["status"] == "applied"
    assert body["affected_count"] == 1
    assert body["run_data_revisions"][0]["data_revision"] == "1"
    service = FakeCorrectionService.instances[0]
    call_name, cells, kwargs = service.calls[0]
    assert call_name == "mark_invalid"
    assert cells == [cell]
    assert kwargs["ctx"].actor_name == actor_name
    assert kwargs["ctx"].source == "http"
    assert kwargs["reason"] == "Probe fouling"
    assert kwargs["selection_query"] == {"run_id": "run-1"}
    with SessionLocal() as db:
        receipts = [(row.operation, row.result_id) for row in db.query(CommandReceipt)]
    assert receipts == [("curation.mark_invalid", UUID(body["id"]))]
    assert len(revision_calls) == 1


def test_edit_value_endpoint_requires_a_numeric_value(curation_client):
    client, _ = curation_client

    response = client.post(
        "/api/curation/measurements/edit-value",
        json={
            "point": {"data_source_id": str(uuid4()), "column_name": "OD 600", "row_index": 0},
            "measurement_type_id": str(uuid4()),
            "unit": None,
            "reason": "Ambiguous correction",
            "value_text": "one",
        },
        headers=keyed({}),
    )

    assert response.status_code == 422
    assert FakeCorrectionService.instances == []


@pytest.mark.parametrize(
    "error,status,detail",
    [
        (CurationNotFoundError("CurationAction", "a-1"), 404, {"code": "not_found"}),
        (
            CurationConflictError("already reversed", "curation_action_not_applied"),
            409,
            {"code": "curation_action_not_applied", "message": "already reversed"},
        ),
        (
            CurationValidationError("nothing to reverse"),
            422,
            {"code": "invalid_curation_request", "message": "nothing to reverse"},
        ),
    ],
)
@pytest.mark.integration
def test_reverse_endpoint_answers_each_curation_refusal(
    scoped_curation_client, monkeypatch, error, status, detail
):
    client, headers, _, _ = scoped_curation_client

    def fail_reverse(self, action_id, **kwargs):
        raise error

    monkeypatch.setattr(FakeCorrectionService, "reverse_action", fail_reverse)
    response = client.post(
        f"/api/curation/actions/{uuid4()}/reverse", json={"reason": "Undo"}, headers=keyed(headers)
    )

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert "cache-control" not in response.headers
    with SessionLocal() as db:
        assert db.query(CommandReceipt).count() == 0


@pytest.mark.parametrize(
    "path",
    [
        "/api/curation/actions/00000000-0000-0000-0000-00000000000c/reverse",
        "/api/curation/metric-mappings/00000000-0000-0000-0000-00000000000d/remap",
    ],
)
def test_remap_and_reverse_require_an_idempotency_key(curation_client, path):
    client, db = curation_client

    response = client.post(path, json={"reason": "Undo", "measurement_type_code": "glucose"})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }
    assert FakeCorrectionService.instances == []
    db.commit.assert_not_called()


def test_curation_routes_require_auth(client):
    response = client.post(
        "/api/curation/measurements/mark-suspect",
        json={
            "points": [{"data_source_id": str(uuid4()), "column_name": "OD 600", "row_index": 0}],
            "reason": "Review",
        },
    )

    assert response.status_code == 401


class FakeDB:
    """Minimal DB object for run curation action list tests."""

    def __init__(self, run_id, action):
        self.workspace_id = uuid4()
        self.run = SimpleNamespace(id=run_id, workspace_id=self.workspace_id)
        self.action = action
        self.action_query = FakeQuery([self.action])

    def query(self, model, *_columns):
        if model is Run:
            return FilteringQuery([self.run])
        if model is CurationAction:
            return self.action_query
        raise AssertionError(f"Unexpected query for {model!r}")

    def execute(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        if entity is CurationReplayOutcome:
            return []
        raise AssertionError(f"Unexpected statement for {entity!r}")


def test_list_run_curation_actions_returns_action_summaries(http_request, principal_factory):
    run_id = uuid4()
    action = _action()
    db = FakeDB(run_id, action)

    result = list_run_curation_actions(
        request=http_request(path=f"/api/runs/{run_id}/curation-actions"),
        run_id=run_id,
        limit=50,
        offset=0,
        actor=principal_factory(
            "viewer",
            display_name="curator",
            workspace_id=db.workspace_id,
        ),
        db=db,
    )

    assert result.run_id == run_id
    assert result.total == 1
    assert result.actions[0].id == action.id
    assert result.actions[0].affected_count == 1
    assert (result.limit, result.offset) == (50, 0)
    assert len(db.action_query.criteria) == 2


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_edit_value_request_rejects_non_finite_value(bad):
    """A curated value edit writes into the same column ingestion fills (#649)."""
    with pytest.raises(ValidationError, match="finite"):
        EditValueRequest(
            point=PointAddress(data_source_id=uuid4(), column_name="OD 600", row_index=0),
            measurement_type_id=uuid4(),
            unit=None,
            reason="calibration drift",
            value_numeric=bad,
        )


@pytest.mark.integration
def test_a_curation_write_replays_its_key_and_refuses_a_missing_or_reused_one(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Curation idempotency")
    ingest(client, auth, "curation-idempotency.csv", "Time (h),Glucose (g/L)\n0,13.0\n", run_id)
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    stored = listing.json()["measurements"][0]
    point = {key: stored[key] for key in ("data_source_id", "column_name", "row_index")}
    body = {"points": [point], "reason": "Probe drift"}
    route = "/api/curation/measurements/mark-suspect"
    key = f"curation-{uuid4()}"

    unkeyed = client.post(route, json=body, headers=headers)
    first = client.post(route, json=body, headers=keyed(headers, key))
    replay = client.post(route, json=body, headers=keyed(headers, key))
    reused = client.post(route, json={**body, "reason": "Other"}, headers=keyed(headers, key))

    assert unkeyed.status_code == 422, unkeyed.text
    assert unkeyed.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }
    assert first.status_code == 200, first.text
    assert REPLAYED_HEADER not in first.headers
    assert replay.status_code == 200, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"
    assert replay.headers[RECEIPT_ID_HEADER] == first.headers[RECEIPT_ID_HEADER]
    assert replay.json() == first.json()
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"
    with SessionLocal() as db:
        actions = db.query(CurationAction).filter(
            CurationAction.audit_target_metadata.contains({"run_ids": [run_id]})
        )
        assert [action.id for action in actions] == [UUID(first.json()["id"])]
        assert db.get_one(Run, UUID(run_id)).data_revision == int(
            first.json()["run_data_revisions"][0]["data_revision"]
        )
