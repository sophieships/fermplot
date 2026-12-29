"""Run fact declarations, their evidence, and their scoped command behavior."""

from datetime import UTC, datetime
from typing import get_args
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.rate_limit import limiter
from app.db.corpus.loader import load_corpus
from app.db.corpus.manifest import EventType
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import AuditLog, Run, Workspace
from tests.corpus_loader_fixtures import _one_entry_manifest, adopt_corpus_gas_units

pytestmark = pytest.mark.integration


@pytest.fixture
def run_fact_client(requires_postgres, api_client, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setattr(limiter, "enabled", False)
    with SessionLocal() as db:
        seed_development(db)
    return api_client()


@pytest.fixture
def recorded_run_event(run_fact_client):
    with SessionLocal() as db:
        run = Run(name="Run facts", workspace_id=DEVELOPMENT_SANDBOX_ID)
        db.add(run)
        db.commit()
        run_path = f"/api/runs/{run.id}"
    response = run_fact_client.post(
        f"{run_path}/events",
        headers={"Idempotency-Key": "record-harvest"},
        json={"event_type": "Harvest"},
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    return run_path, result["id"], result["data_revision"]


def test_catalogs_are_global_and_ordered(run_fact_client, api_client, principal_factory):
    reader = api_client(principal=principal_factory(roles=[]), client=run_fact_client)
    kinds = reader.get("/api/event-kinds")
    modes = reader.get("/api/operation-modes")
    assert kinds.status_code == modes.status_code == 200
    assert [row["code"] for row in kinds.json()] == [
        "inoculation",
        "transfer",
        "feed_start",
        "induction",
        "temperature_shift",
        "production_start",
        "antifoam_addition",
        "foam_out",
        "contamination_detected",
        "utility_upset",
        "probe_calibration",
        "partial_harvest",
        "final_harvest",
        "unassigned",
    ]
    assert [row["label"] for row in modes.json()] == [
        "Batch",
        "Fed-batch",
        "Repeated or semi-continuous",
        "Continuous",
        "Perfusion",
    ]


def test_recorded_labels_are_preserved_and_classified(run_fact_client, recorded_run_event):
    run_path, _, _ = recorded_run_event
    path = f"{run_path}/events"
    for index, label in enumerate((" FEED_START ", "Unknown transition", "temperature_shift")):
        response = run_fact_client.post(
            path, headers={"Idempotency-Key": f"record-event-{index}"}, json={"event_type": label}
        )
        assert response.status_code == 201, response.text
    response = run_fact_client.get(path)
    assert response.status_code == 200, response.text
    assert {row["event_type"]: row["event_kind"] for row in response.json()["events"]} == {
        "Harvest": "final_harvest",
        " FEED_START ": "feed_start",
        "Unknown transition": "unassigned",
        "temperature_shift": "temperature_shift",
    }


def test_every_manifest_event_type_is_classified(run_fact_client, recorded_run_event):
    run_path, _, _ = recorded_run_event
    path = f"{run_path}/events"
    labels = get_args(EventType)
    for label in labels:
        response = run_fact_client.post(
            path, json={"event_type": label}, headers={"Idempotency-Key": f"manifest-{label}"}
        )
        assert response.status_code == 201, response.text
    response = run_fact_client.get(path)
    assert response.status_code == 200, response.text
    assigned = {
        row["event_type"] for row in response.json()["events"] if row["event_kind"] != "unassigned"
    }
    assert set(labels) <= assigned


def test_corpus_ingestion_assigns_an_event_with_a_retired_alias_to_unassigned(
    run_fact_client, tmp_path
):
    adopt_corpus_gas_units()
    manifest = _one_entry_manifest(
        tmp_path / "source",
        changes={"events": [{"event_type": "harvest", "description": "Recorded", "time_hours": 1}]},
    )
    with SessionLocal() as db:
        db.execute(text("UPDATE event_kinds SET retired_at = now() WHERE code = 'final_harvest'"))
        db.commit()
        workspace = db.get_one(Workspace, DEVELOPMENT_SANDBOX_ID)
        summary = load_corpus(
            db, manifest, workspace=workspace, actor="tester", storage_root=tmp_path / "retained"
        )
        assert summary.created == 1, summary
        run_id = db.scalar(select(Run.id).where(Run.workspace_id == workspace.id))
    response = run_fact_client.get(f"/api/runs/{run_id}/events")
    assert response.status_code == 200, response.text
    (recorded,) = response.json()["events"]
    assert (recorded["event_type"], recorded["event_kind"]) == ("harvest", "unassigned")


def test_corpus_adoption_recovers_the_mode_and_preserves_a_persons_clear(run_fact_client, tmp_path):
    adopt_corpus_gas_units()
    with SessionLocal() as db:
        workspace = db.get_one(Workspace, DEVELOPMENT_SANDBOX_ID)

        def load(name):
            return load_corpus(
                db,
                _one_entry_manifest(tmp_path / name, corpus_name=name),
                workspace=workspace,
                actor="tester",
                storage_root=tmp_path / "retained",
            )

        assert load("original-corpus").created == 1
        run = db.scalars(select(Run).where(Run.workspace_id == workspace.id)).one()
        loaded = run.data_revision
        run.operation_mode = None
        run.operation_mode_origin = None
        db.commit()

        assert load("adopting-corpus").adopted == 1
        db.refresh(run)
        assert run.operation_mode == "fed_batch"
        assert run.operation_mode_origin == {
            "kind": "source",
            "source": "corpus_manifest",
            "source_label": "fed_batch",
        }
        assert run.data_revision == loaded + 1
        run_path = f"/api/runs/{run.id}"

        cleared = run_fact_client.put(
            f"{run_path}/operation-mode",
            headers=_headers(run_path, loaded + 1, "clear-adopted-mode"),
            json={"operation_mode": None, "change_reason": "correction"},
        )
        assert cleared.status_code == 200, cleared.text
        db.rollback()

        assert load("after-clear").adopted == 1
        db.refresh(run)
        assert run.operation_mode is None
        assert run.operation_mode_origin["kind"] == "person"
        assert run.data_revision == loaded + 2


def _headers(run_path, revision, key):
    return {"If-Match": f'"run:{run_path.rsplit("/", 1)[-1]}:{revision}"', "Idempotency-Key": key}


def _audit_row(receipt):
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.receipt_id == UUID(receipt["receipt_id"]))
        ).one()


def test_a_scientist_can_reclassify_an_event_and_record_its_trigger(
    run_fact_client, recorded_run_event, api_client, principal_factory
):
    run_path, event_id, revision = recorded_run_event
    path = f"{run_path}/events/{event_id}"
    trigger = {"kind": "criterion", "metric": "glucose", "operator": "<=", "value": 1.5}
    body = {"event_kind": "transfer", "trigger": trigger, "change_reason": "correction"}
    headers = _headers(run_path, revision, "declare-transfer")
    response = run_fact_client.patch(path, json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["result"]["data_revision"] == str(int(revision) + 1)
    row = run_fact_client.get(f"{run_path}/events").json()["events"][0]
    assert (row["event_type"], row["event_kind"], row["trigger"]) == (
        "Harvest",
        "transfer",
        trigger,
    )
    charted = run_fact_client.get(
        f"{run_path}/data", params={"series_representation": "acquisition-v2"}
    ).json()["events"]
    assert [(event["event_type"], event["event_kind"]) for event in charted] == [
        ("Harvest", "transfer")
    ]
    assert row["kind_origin"]["kind"] == "person"
    assert row["kind_origin"]["principal_id"] == str(DEVELOPER_USER_ID)
    assert row["kind_origin"]["actor"]
    assert datetime.fromisoformat(row["kind_origin"]["at"]).tzinfo == UTC

    replay = run_fact_client.patch(path, json=body, headers=headers)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == response.json()
    audit = _audit_row(response.json())
    assert (audit.action, audit.target_type, audit.target_id, audit.principal_id) == (
        "update",
        "run_event",
        event_id,
        DEVELOPER_USER_ID,
    )
    assert audit.before_json["event_kind"] == "final_harvest"
    assert audit.after_json["event_kind"] == "transfer"
    assert audit.after_json["trigger"] == trigger

    assert (
        run_fact_client.patch(
            path, json=body, headers={**headers, "Idempotency-Key": "stale-edit"}
        ).status_code
        == 412
    )
    assert (
        run_fact_client.patch(
            path, json=body, headers={"Idempotency-Key": "missing-match"}
        ).status_code
        == 428
    )
    assert (
        run_fact_client.patch(
            f"{run_path}/events/{uuid4()}", json=body, headers=headers
        ).status_code
        == 404
    )

    viewer = principal_factory("viewer", workspace_id=DEVELOPMENT_SANDBOX_ID, roles=[])
    api_client(authorization=viewer, client=run_fact_client)
    assert run_fact_client.patch(path, headers=headers, json=body).status_code == 403


def test_trigger_and_retirement_refusals(run_fact_client, recorded_run_event):
    run_path, event_id, revision = recorded_run_event
    path = f"{run_path}/events/{event_id}"
    headers = _headers(run_path, revision, "rejected-event")
    refused = run_fact_client.patch(
        path,
        headers=headers,
        json={
            "event_kind": "temperature_shift",
            "trigger": {"kind": "time"},
            "change_reason": "correction",
        },
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "event_trigger_not_allowed"
    with SessionLocal() as db:
        with pytest.raises(IntegrityError, match="ck_run_events_trigger_kind"):
            db.execute(
                text("""
                    UPDATE run_events SET event_kind = 'temperature_shift', trigger = '{"kind":"time"}'
                    WHERE id = :id
                """),
                {"id": event_id},
            )
        db.rollback()
        db.execute(text("UPDATE event_kinds SET retired_at = now() WHERE code = 'transfer'"))
        db.commit()
    retired = run_fact_client.patch(
        path, headers=headers, json={"event_kind": "transfer", "change_reason": "correction"}
    )
    assert retired.status_code == 422
    assert retired.json()["detail"]["code"] == "event_kind_unavailable"


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("kind_origin", "[]", "ck_run_events_kind_origin_shape"),
        ("kind_origin", "{}", "ck_run_events_kind_origin_shape"),
        ("kind_origin", '{"kind":"time"}', "ck_run_events_kind_origin_shape"),
        ("trigger", "null", "ck_run_events_trigger_shape"),
        ("trigger", "{}", "ck_run_events_trigger_shape"),
        ("trigger", '{"kind":"person"}', "ck_run_events_trigger_shape"),
    ],
)
def test_database_rejects_unrecognized_json_shapes(recorded_run_event, field, value, constraint):
    _, event_id, _ = recorded_run_event
    with SessionLocal() as db, pytest.raises(IntegrityError, match=constraint):
        db.execute(
            text(
                f"UPDATE run_events SET event_kind = 'transfer', {field} = CAST(:value AS jsonb) WHERE id = :id"
            ),
            {"value": value, "id": event_id},
        )


def test_operation_mode_declaration_and_refusals(
    run_fact_client, recorded_run_event, api_client, principal_factory
):
    run_path, _, revision = recorded_run_event
    path = f"{run_path}/operation-mode"
    body = {"operation_mode": "fed_batch", "change_reason": "correction"}
    headers = _headers(run_path, revision, "declare-fed-batch")
    response = run_fact_client.put(path, headers=headers, json=body)
    assert response.status_code == 200, response.text
    detail = run_fact_client.get(run_path).json()
    assert detail["operation_mode"] == "fed_batch"
    assert detail["operation_mode_origin"]["kind"] == "person"
    assert detail["operation_mode_origin"]["principal_id"] == str(DEVELOPER_USER_ID)

    replay = run_fact_client.put(path, headers=headers, json=body)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == response.json()
    audit = _audit_row(response.json())
    assert (audit.action, audit.target_type, audit.target_id, audit.principal_id) == (
        "update",
        "run",
        run_path.rsplit("/", 1)[-1],
        DEVELOPER_USER_ID,
    )
    assert audit.before_json["operation_mode"] is None
    assert audit.after_json["operation_mode"] == "fed_batch"
    assert detail["data_revision"] == str(int(revision) + 1)

    assert (
        run_fact_client.put(
            path, json=body, headers={**headers, "Idempotency-Key": "stale-mode"}
        ).status_code
        == 412
    )
    assert (
        run_fact_client.put(
            path, json=body, headers={"Idempotency-Key": "missing-mode-match"}
        ).status_code
        == 428
    )
    assert (
        run_fact_client.put(
            f"/api/runs/{uuid4()}/operation-mode", json=body, headers=headers
        ).status_code
        == 404
    )

    viewer = principal_factory("viewer", workspace_id=DEVELOPMENT_SANDBOX_ID, roles=[])
    api_client(authorization=viewer, client=run_fact_client)
    assert run_fact_client.put(path, headers=headers, json=body).status_code == 403


def test_run_list_uses_the_declared_operation_mode(run_fact_client, recorded_run_event):
    run_path, _, revision = recorded_run_event
    run_id = run_path.rsplit("/", 1)[-1]
    with SessionLocal() as db:
        run = db.get_one(Run, UUID(run_id))
        run.run_metadata = {"operation_mode": "fed_batch"}
        db.commit()

    def matching_runs():
        response = run_fact_client.get("/api/runs", params={"operation_mode": "fed_batch"})
        assert response.status_code == 200, response.text
        return response.json()["runs"]

    assert matching_runs() == []
    declared = run_fact_client.put(
        f"{run_path}/operation-mode",
        json={"operation_mode": "fed_batch", "change_reason": "correction"},
        headers=_headers(run_path, revision, "list-declared-mode"),
    )
    assert declared.status_code == 200, declared.text
    assert [(run["id"], run["operation_mode"]) for run in matching_runs()] == [
        (run_id, "fed_batch")
    ]
    facets = run_fact_client.get("/api/runs/facets")
    assert facets.status_code == 200, facets.text
    assert facets.json()["facets"]["operation_mode"] == {
        "buckets": [{"value": "fed_batch", "count": 1}],
        "missing_count": 0,
    }

    cleared = run_fact_client.put(
        f"{run_path}/operation-mode",
        json={"operation_mode": None, "change_reason": "correction"},
        headers=_headers(run_path, declared.json()["result"]["data_revision"], "list-cleared-mode"),
    )
    assert cleared.status_code == 200, cleared.text
    assert matching_runs() == []
