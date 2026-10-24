"""Tests for curation correction API endpoints."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.api.endpoints.curation import list_run_curation_actions
from app.db.database import SessionLocal
from app.models.domain import (
    CommandReceipt, CurationAction, Measurement, MeasurementNormalized, Run,
)
from app.schemas.curation import EditValueRequest
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
    SynchronousRemapError,
)
from app.services.run_data_revisions import RunDataRevision
from tests.db_doubles import FakeQuery
from tests.identity_doubles import FakeQuery as FilteringQuery
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    prepare_ingest_env,
    register_scientist_key,
)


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
        "target_identity": None,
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
        "app.api.endpoints.curation.bump_run_data_revisions",
        fake_bump,
    )
    return revision_calls


@pytest.fixture
def curation_client(fake_curation, api_client, principal_factory):
    db = MagicMock()
    db.revision_calls = fake_curation
    actor = principal_factory("scientist", display_name="curator")
    return api_client(principal=actor, authorization=actor, db=db), db


@pytest.fixture
def scoped_curation_client(requires_postgres, client, fake_curation, monkeypatch):
    api_key, actor_name = register_scientist_key(monkeypatch)
    return client, {"X-Api-Key": api_key}, fake_curation, actor_name


@pytest.mark.integration
def test_mark_invalid_endpoint_calls_correction_service(scoped_curation_client):
    client, headers, revision_calls, actor_name = scoped_curation_client
    measurement_id = uuid4()

    response = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "measurement_ids": [str(measurement_id), str(measurement_id)],
            "reason": "Probe fouling",
            "selection_query": {"run_id": "run-1"},
        },
        headers=headers,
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
    assert kwargs["ctx"].actor_name == actor_name
    assert kwargs["ctx"].source == "http"
    assert kwargs["reason"] == "Probe fouling"
    assert kwargs["selection_query"] == {"run_id": "run-1"}
    with SessionLocal() as db:
        receipts = [(row.operation, row.result_id) for row in db.query(CommandReceipt)]
    assert receipts == [("curation.mark_invalid", UUID(body["id"]))]
    assert len(revision_calls) == 1


def test_edit_value_endpoint_requires_exactly_one_value(curation_client):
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
    assert response.json()["detail"] == {"code": "not_found"}
    db.rollback.assert_called_once()


@pytest.mark.parametrize("error,status,detail", [
    (CurationNotFoundError("CurationAction", "a-1"), 404, {"code": "not_found"}),
    (CurationConflictError("already reversed"), 409, "already reversed"),
    (CurationValidationError("nothing to reverse"), 422, "nothing to reverse"),
    (
        RemapMetricError(
            "reprocess failed",
            SimpleNamespace(
                id="00000000-0000-0000-0000-00000000000a", action_type="reverse_action",
                status="failed",
            ),
        ),
        500,
        {
            "code": "reverse_action_reprocess_failed", "message": "reprocess failed",
            "curation_action_id": "00000000-0000-0000-0000-00000000000a", "status": "failed",
        },
    ),
    (
        SynchronousRemapError(UUID("00000000-0000-0000-0000-00000000000b")),
        500,
        {
            "code": "remap_metric_reprocess_failed",
            "message": "The remap failed and no changes were applied.",
            "job_id": "00000000-0000-0000-0000-00000000000b", "status": "dead_letter",
        },
    ),
])
def test_reverse_endpoint_answers_each_curation_refusal(curation_client, monkeypatch, error,
                                                        status, detail):
    client, _ = curation_client

    def fail_reverse(self, action_id, **kwargs):
        raise error

    monkeypatch.setattr(FakeCorrectionService, "reverse_action", fail_reverse)
    response = client.post(f"/api/curation/actions/{uuid4()}/reverse", json={"reason": "Undo"})

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert "cache-control" not in response.headers


def test_curation_routes_require_auth(client):
    response = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"measurement_ids": [str(uuid4())], "reason": "Review"},
    )

    assert response.status_code == 401


class FakeDB:
    """Minimal DB object for run curation action list tests."""

    def __init__(self, run_id, action):
        self.workspace_id = uuid4()
        self.run = SimpleNamespace(id=run_id, workspace_id=self.workspace_id)
        self.action = action
        self.action_query = FakeQuery([self.action])

    def query(self, model):
        if model is Run:
            return FilteringQuery([self.run])
        if model is CurationAction:
            return self.action_query
        raise AssertionError(f"Unexpected query for {model!r}")


def test_list_run_curation_actions_returns_action_summaries(http_request, principal_factory):
    run_id = uuid4()
    measurement_id = uuid4()
    action = _action(affected_measurement_ids=[str(measurement_id)])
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
        EditValueRequest(reason="calibration drift", value_numeric=bad)


@pytest.mark.integration
def test_quality_tab_rows_are_accepted_as_curation_targets(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The rows the Quality tab lists carry the ids its curation writes need (#1275)."""
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Quality tab curation targets")
    ingest(
        client,
        api_key,
        "quality-tab-targets.csv",
        "Time (h),Glucose (g/L),pH (furlongs)\n0,13.0,1\n2,15.0,2\n",
        run_id,
    )

    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    assert listing.status_code == 200, listing.text
    rows = listing.json()["measurements"]
    glucose = sorted(
        (row for row in rows if row["variable_display_name"] == "Glucose (g/L)"),
        key=lambda row: row["time_hours"],
    )
    assert [(row["time_hours"], row["value_numeric"]) for row in glucose] == [
        (0.0, 13.0),
        (2.0, 15.0),
    ]
    uncurated = [row for row in rows if row["variable_display_name"] == "pH (furlongs)"]
    assert [row["measurement_id"] for row in uncurated] == [None, None]

    suspect = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"measurement_ids": [glucose[0]["measurement_id"]], "reason": "Probe drift"},
        headers=headers,
    )
    assert suspect.status_code == 200, suspect.text
    edit = client.post(
        f"/api/curation/measurements/{glucose[1]['measurement_id']}/edit-value",
        json={"reason": "Transcription error", "value_numeric": 14.5},
        headers=headers,
    )
    assert edit.status_code == 200, edit.text

    history = client.get(f"/api/runs/{run_id}/curation-actions", headers=headers)
    assert history.status_code == 200, history.text
    assert sorted(
        (action["action_type"], action["affected_measurement_ids"])
        for action in history.json()["actions"]
    ) == [
        ("edit_value", [glucose[1]["measurement_id"]]),
        ("mark_suspect", [glucose[0]["measurement_id"]]),
    ]
    with SessionLocal() as db:
        curated = {
            str(row.normalized_measurement_id): (row.quality, row.value_numeric)
            for row in db.query(Measurement).filter(Measurement.run_id == run_id)
        }
    assert curated[glucose[0]["id"]] == ("suspect", 13.0)
    assert curated[glucose[1]["id"]] == ("good", 14.5)


@pytest.mark.integration
def test_quality_tab_rows_show_the_curated_value_and_quality_after_an_edit(
    requires_postgres, client, monkeypatch, tmp_path
):
    """A curated edit shows on the Quality tab listing beside the unchanged source row (#1286)."""
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Quality tab curated values")
    ingest(
        client,
        api_key,
        "quality-tab-curated.csv",
        "Time (h),Glucose (g/L),pH (furlongs)\n0,13.0,1\n2,15.0,2\n",
        run_id,
    )

    def listing():
        response = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["measurements"]

    glucose_before = sorted(
        (row for row in listing() if row["variable_display_name"] == "Glucose (g/L)"),
        key=lambda row: row["time_hours"],
    )
    edited_id = glucose_before[0]["measurement_id"]
    suspect = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"measurement_ids": [edited_id], "reason": "Probe drift"},
        headers=headers,
    )
    assert suspect.status_code == 200, suspect.text
    edit = client.post(
        f"/api/curation/measurements/{edited_id}/edit-value",
        json={"reason": "Transcription error", "value_numeric": 12.5},
        headers=headers,
    )
    assert edit.status_code == 200, edit.text

    rows = listing()
    glucose = sorted(
        (row for row in rows if row["variable_display_name"] == "Glucose (g/L)"),
        key=lambda row: row["time_hours"],
    )
    assert [
        (
            row["time_hours"],
            row["value_numeric"],
            row["quality"],
            row["curated_value_numeric"],
            row["curated_quality"],
        )
        for row in glucose
    ] == [
        (0.0, 13.0, "good", 12.5, "suspect"),
        (2.0, 15.0, "good", 15.0, "good"),
    ]
    uncurated = [row for row in rows if row["variable_display_name"] == "pH (furlongs)"]
    assert [(row["curated_value_numeric"], row["curated_quality"]) for row in uncurated] == [
        (None, None),
        (None, None),
    ]


@pytest.mark.integration
def test_quality_tab_reads_one_metric_window_and_the_curatable_metrics(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The Quality tab asks the server for one metric's rows in a window, not the whole run (#1287)."""
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Quality tab scoped reads")
    ingest(
        client,
        api_key,
        "quality-tab-scoped.csv",
        "Time (h),Glucose (g/L),OD 600,pH (furlongs)\n"
        "0.5,11.0,0.1,1\n1.0,12.0,0.2,2\n2.0,13.0,0.3,3\n",
        run_id,
    )

    metrics = client.get(f"/api/runs/{run_id}/curation-metrics", headers=headers)
    assert metrics.status_code == 200, metrics.text
    listed = metrics.json()["metrics"]
    assert [(metric["label"], metric["count"]) for metric in listed] == [
        ("Glucose concentration", 3),
        ("Optical density (600nm)", 3),
    ]
    glucose_id = listed[0]["id"]

    window = client.get(
        "/api/data/normalized",
        params={
            "run_id": run_id,
            "measurement_type_id": glucose_id,
            "start_hours": 1.0,
            "end_hours": 2.0,
        },
        headers=headers,
    )
    assert window.status_code == 200, window.text
    rows = window.json()["measurements"]
    assert [(row["time_hours"], row["value_numeric"]) for row in rows] == [
        (1.0, 12.0),
        (2.0, 13.0),
    ]
    assert window.json()["total"] == 2
    assert all(row["measurement_id"] is not None for row in rows)

    with SessionLocal() as db:
        db.query(MeasurementNormalized).filter(
            MeasurementNormalized.id == rows[0]["id"]
        ).update({MeasurementNormalized.time_hours: float("nan")})
        db.commit()

    metrics = client.get(f"/api/runs/{run_id}/curation-metrics", headers=headers)
    assert [(metric["label"], metric["count"]) for metric in metrics.json()["metrics"]] == [
        ("Glucose concentration", 2),
        ("Optical density (600nm)", 3),
    ]
    opened = client.get(
        "/api/data/normalized",
        params={"run_id": run_id, "measurement_type_id": glucose_id, "start_hours": 0.0},
        headers=headers,
    )
    assert [row["time_hours"] for row in opened.json()["measurements"]] == [0.5, 2.0]


@pytest.mark.integration
def test_curation_history_pages_by_offset(requires_postgres, client, monkeypatch, tmp_path):
    """History past one page continues on the next instead of stopping at 50 (#1287)."""
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Quality tab history paging")
    started = datetime(2026, 10, 1, tzinfo=timezone.utc)
    with SessionLocal() as db:
        for minute in range(51):
            db.add(
                CurationAction(
                    workspace_id=INGEST_WORKSPACE_ID,
                    action_type="mark_suspect",
                    status="applied",
                    actor="curator",
                    reason=f"action {minute}",
                    affected_measurement_ids=[],
                    audit_target_metadata={"run_ids": [run_id]},
                    created_at=started + timedelta(minutes=minute),
                )
            )
        db.commit()

    first = client.get(
        f"/api/runs/{run_id}/curation-actions", params={"limit": 50}, headers=headers
    )
    assert first.status_code == 200, first.text
    page = first.json()
    assert (page["total"], page["limit"], page["offset"], len(page["actions"])) == (51, 50, 0, 50)
    assert page["actions"][0]["reason"] == "action 50"

    second = client.get(
        f"/api/runs/{run_id}/curation-actions",
        params={"limit": 50, "offset": 50},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    page = second.json()
    assert (page["total"], page["limit"], page["offset"]) == (51, 50, 50)
    assert [action["reason"] for action in page["actions"]] == ["action 0"]
