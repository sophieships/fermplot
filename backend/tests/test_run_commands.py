"""Run writers under the scoped command runner: keys, receipts, replay and the database checks."""

import hashlib
from uuid import UUID, uuid4

import pytest

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import AuditLog, CommandReceipt, Run, Workspace
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    register_ingest_principal,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

API_KEY = "run-commands-core"


def _authorize(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())
    register_ingest_principal(API_KEY)


def _headers(key: str | None = None) -> dict[str, str]:
    headers = {"X-Api-Key": API_KEY}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _create_run(name: str, workspace_id: UUID = INGEST_WORKSPACE_ID) -> UUID:
    with SessionLocal() as db:
        run = Run(workspace_id=workspace_id, name=name, status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        return run.id


def _audit_rows(run_id: UUID, action: str) -> int:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.target_id == str(run_id), AuditLog.action == action)
            .count()
        )


def _receipts(operation: str) -> int:
    with SessionLocal() as db:
        return db.query(CommandReceipt).filter(CommandReceipt.operation == operation).count()


def test_rename_answers_a_receipt_that_replays_and_refuses_a_reused_key(
    requires_postgres, client, monkeypatch
):
    _authorize(monkeypatch)
    run_id = _create_run("rename me")
    key = f"rename-{uuid4()}"
    before = _receipts("run.update")

    first = client.patch(f"/api/runs/{run_id}", json={"name": "renamed"}, headers=_headers(key))
    assert first.status_code == 200, first.text
    receipt = first.json()
    assert receipt["operation"] == "run.update"
    assert receipt["result"] == {"kind": "run", "id": str(run_id), "data_revision": "0"}
    assert first.headers[RECEIPT_ID_HEADER] == receipt["receipt_id"]
    assert REPLAYED_HEADER not in first.headers

    replay = client.patch(f"/api/runs/{run_id}", json={"name": "renamed"}, headers=_headers(key))
    assert replay.status_code == 200, replay.text
    assert replay.json()["receipt_id"] == receipt["receipt_id"]
    assert replay.headers[REPLAYED_HEADER] == "true"

    reused = client.patch(f"/api/runs/{run_id}", json={"name": "other"}, headers=_headers(key))
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"

    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["name"] == "renamed"
    assert _receipts("run.update") == before + 1
    assert _audit_rows(run_id, "update") == 1


def test_a_write_without_a_key_changes_nothing(requires_postgres, client, monkeypatch):
    _authorize(monkeypatch)
    run_id = _create_run("keyless")

    response = client.patch(f"/api/runs/{run_id}", json={"name": "changed"}, headers=_headers())

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "idempotency_key_required"
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["name"] == "keyless"


def test_a_run_in_another_workspace_is_not_found(requires_postgres, client, monkeypatch):
    _authorize(monkeypatch)
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.commit()
        other_id = other.id
    run_id = _create_run("hidden", other_id)
    before = _receipts("run.update")

    hidden = client.patch(
        f"/api/runs/{run_id}", json={"name": "taken"}, headers=_headers(f"hidden-{uuid4()}")
    )

    assert hidden.status_code == 404, hidden.text
    assert hidden.json() == {"detail": {"code": "not_found"}}
    assert _receipts("run.update") == before
    with SessionLocal() as db:
        assert db.get(Run, run_id).name == "hidden"


def test_archive_is_an_audited_status_change_and_repeating_it_is_a_no_op(
    requires_postgres, client, monkeypatch
):
    _authorize(monkeypatch)
    run_id = _create_run("archive me")

    archived = client.delete(
        f"/api/runs/{run_id}", params={"reason": "done"}, headers=_headers(f"archive-{uuid4()}")
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["result"]["kind"] == "run"
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["status"] == "archived"
    assert _audit_rows(run_id, "delete") == 1

    repeated = client.delete(f"/api/runs/{run_id}", headers=_headers(f"archive-{uuid4()}"))
    assert repeated.status_code == 200, repeated.text
    assert _audit_rows(run_id, "delete") == 1

    restored = client.patch(
        f"/api/runs/{run_id}", json={"status": "completed"}, headers=_headers(f"restore-{uuid4()}")
    )
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["status"] == "completed"


def test_events_and_phases_publish_data_revisions_only_when_the_plot_changes(
    requires_postgres, client, monkeypatch
):
    _authorize(monkeypatch)
    run_id = _create_run("annotated")

    event = client.post(
        f"/api/runs/{run_id}/events",
        json={"event_type": "induction", "event_ts_utc": "2025-01-01T08:00:00Z"},
        headers=_headers(f"event-{uuid4()}"),
    )
    assert event.status_code == 201, event.text
    assert event.json()["result"]["kind"] == "run_event"
    assert event.json()["result"]["data_revision"] == "1"

    phase = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", "start_event_id": event.json()["result"]["id"]},
        headers=_headers(f"phase-{uuid4()}"),
    )
    assert phase.status_code == 201, phase.text
    assert phase.json()["result"]["data_revision"] == "2"
    phase_id = phase.json()["result"]["id"]

    unchanged = client.put(
        f"/api/runs/{run_id}/phases/{phase_id}",
        json={"phase_type": "production"},
        headers=_headers(f"phase-same-{uuid4()}"),
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["result"]["data_revision"] == "2"

    changed = client.put(
        f"/api/runs/{run_id}/phases/{phase_id}",
        json={"description": "fed-batch"},
        headers=_headers(f"phase-changed-{uuid4()}"),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["data_revision"] == "3"
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["data_revision"] == "3"
