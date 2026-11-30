"""Run writers under the scoped command runner: keys, receipts, replay and the database checks."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import AuditLog, CommandReceipt, Run, Workspace
from tests.unit_resolution_support import authorize_ingest_api_key, create_run, ingest_principal

pytestmark = [pytest.mark.core, pytest.mark.integration]

API_KEY = "run-commands-core"


def _headers(key: str | None = None) -> dict[str, str]:
    headers = {"X-Api-Key": API_KEY}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _run(name: str) -> UUID:
    return UUID(create_run(name))


def _audit_entries(run_id: UUID, action: str) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.target_id == str(run_id), AuditLog.action == action)
            .order_by(AuditLog.id)
            .all()
        )


def _audit_rows(run_id: UUID, action: str) -> int:
    return len(_audit_entries(run_id, action))


def _receipts(operation: str) -> int:
    with SessionLocal() as db:
        return db.query(CommandReceipt).filter(CommandReceipt.operation == operation).count()


def test_rename_answers_a_receipt_that_replays_and_refuses_a_reused_key(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("rename me")
    with SessionLocal() as db:
        db.get_one(Run, run_id).description = "Keep this description"
        db.commit()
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

    detail = client.get(f"/api/runs/{run_id}", headers=_headers()).json()
    assert detail["name"] == "renamed"
    assert detail["description"] == "Keep this description"
    assert _receipts("run.update") == before + 1
    assert _audit_rows(run_id, "update") == 1


def test_run_data_sends_an_empty_censored_assay_list(requires_postgres, client, monkeypatch):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("no assays")

    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v1"},
        headers=_headers(),
    )

    assert response.status_code == 200, response.text
    assert response.json()["assay_censored_results"] == []


def test_an_edit_and_an_archive_without_a_key_commit_each_with_its_own_receipt(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("keyless")

    renamed = client.patch(f"/api/runs/{run_id}", json={"name": "changed"}, headers=_headers())
    archived = client.delete(f"/api/runs/{run_id}", headers=_headers())
    repeated = client.delete(f"/api/runs/{run_id}", headers=_headers())

    for response, operation in (
        (renamed, "run.update"),
        (archived, "run.archive"),
        (repeated, "run.archive"),
    ):
        assert response.status_code == 200, response.text
        assert REPLAYED_HEADER not in response.headers
        with SessionLocal() as db:
            receipt = db.get(CommandReceipt, UUID(response.json()["receipt_id"]))
        assert (receipt.operation, receipt.result_id) == (operation, run_id)
        assert receipt.idempotency_key == response.json()["idempotency_key"]
    assert archived.json()["receipt_id"] != repeated.json()["receipt_id"]
    detail = client.get(f"/api/runs/{run_id}", headers=_headers()).json()
    assert (detail["name"], detail["status"]) == ("changed", "archived")
    assert (_audit_rows(run_id, "update"), _audit_rows(run_id, "delete")) == (1, 1)


def test_an_event_without_a_key_is_refused_and_writes_nothing(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("keyless event")

    response = client.post(
        f"/api/runs/{run_id}/events",
        json={"event_type": "induction", "event_ts_utc": "2025-01-01T08:00:00Z"},
        headers=_headers(),
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "idempotency_key_required"
    assert client.get(f"/api/runs/{run_id}/events", headers=_headers()).json()["events"] == []
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["data_revision"] == "0"


def test_a_run_in_another_workspace_is_not_found(requires_postgres, client, monkeypatch):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.commit()
        other_id = other.id
    with SessionLocal() as db:
        hidden_run = Run(workspace_id=other_id, name="hidden", status="completed", timezone="UTC")
        db.add(hidden_run)
        db.commit()
        run_id = hidden_run.id
    before = _receipts("run.update")

    hidden = client.patch(
        f"/api/runs/{run_id}", json={"name": "taken"}, headers=_headers(f"hidden-{uuid4()}")
    )

    assert hidden.status_code == 404, hidden.text
    assert hidden.json() == {"detail": {"code": "not_found"}}
    archived = client.delete(f"/api/runs/{run_id}", headers=_headers(f"hidden-{uuid4()}"))
    assert archived.status_code == 404, archived.text
    assert _receipts("run.update") == before
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert (run.name, run.status) == ("hidden", "completed")


def test_archive_is_an_audited_status_change_and_repeating_it_is_a_no_op(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("archive me")

    archived = client.delete(
        f"/api/runs/{run_id}", params={"reason": "done"}, headers=_headers(f"archive-{uuid4()}")
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["result"]["kind"] == "run"
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["status"] == "archived"
    (audit,) = _audit_entries(run_id, "delete")
    assert (audit.before_json["status"], audit.before_json["archive_reason"]) == ("completed", None)
    assert (audit.after_json["status"], audit.after_json["archive_reason"]) == ("archived", "done")

    repeated = client.delete(f"/api/runs/{run_id}", headers=_headers(f"archive-{uuid4()}"))
    assert repeated.status_code == 200, repeated.text
    assert _audit_rows(run_id, "delete") == 1

    as_completed = client.patch(
        f"/api/runs/{run_id}", json={"status": "completed"}, headers=_headers(f"restore-{uuid4()}")
    )
    assert as_completed.status_code == 409, as_completed.text
    assert as_completed.json()["detail"] == {
        "code": "run_status_move_refused",
        "from": "archived",
        "to": "completed",
    }

    restored = client.patch(
        f"/api/runs/{run_id}", json={"status": "draft"}, headers=_headers(f"restore-{uuid4()}")
    )
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["status"] == "draft"
    (audit,) = _audit_entries(run_id, "update")
    assert (audit.before_json["status"], audit.after_json["status"]) == ("archived", "draft")


@pytest.mark.parametrize(("status", "code"), [("draft", 409), ("running", 422), ("archived", 422)])
def test_a_patch_never_moves_a_live_run(requires_postgres, client, monkeypatch, status, code):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("live")

    moved = client.patch(
        f"/api/runs/{run_id}",
        json={"name": "renamed", "status": status},
        headers=_headers(f"live-{uuid4()}"),
    )

    assert moved.status_code == code, moved.text
    detail = client.get(f"/api/runs/{run_id}", headers=_headers()).json()
    assert (detail["name"], detail["status"]) == ("live", "completed")
    assert _audit_rows(run_id, "update") == 0


def test_events_and_phases_publish_data_revisions_only_when_the_plot_changes(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("annotated")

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


@pytest.mark.parametrize(
    ("method", "body", "message"),
    [
        (
            "POST",
            {"phase_type": "production", "end_event_id": str(uuid4()), "start_time_hours": 0},
            "end_event_id not found",
        ),
        (
            "PUT",
            {"start_time_hours": None},
            "process phase requires start_event_id, start_ts_utc, or start_time_hours",
        ),
        (
            "PUT",
            {"end_time_hours": -1},
            "end_time_hours must be greater than or equal to start_time_hours",
        ),
        (
            "PUT",
            {"start_time_hours": 5, "end_time_hours": 1},
            "end_time_hours must be greater than or equal to start_time_hours",
        ),
        (
            "PUT",
            {"start_ts_utc": "2025-01-02T00:00:00Z", "end_ts_utc": "2025-01-01T00:00:00Z"},
            "end_ts_utc must be greater than or equal to start_ts_utc",
        ),
    ],
)
def test_a_refused_phase_answers_a_coded_422_and_changes_nothing(
    requires_postgres, client, monkeypatch, method, body, message
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("phased")
    phase = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", "start_time_hours": 0},
        headers=_headers(f"phase-{uuid4()}"),
    )
    assert phase.status_code == 201, phase.text
    path = f"/api/runs/{run_id}/phases"
    if method == "PUT":
        path = f"{path}/{phase.json()['result']['id']}"

    refused = client.request(method, path, json=body, headers=_headers(f"refused-{uuid4()}"))

    assert (refused.status_code, refused.json()) == (
        422,
        {"detail": {"code": "invalid_process_phase", "message": message}},
    )
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["data_revision"] == "1"


@pytest.mark.parametrize(
    ("bounds", "message"),
    [
        (
            {"start_time_hours": 5, "end_time_hours": 1},
            "end_time_hours must be greater than or equal to start_time_hours",
        ),
        (
            {"start_ts_utc": "2025-01-02T00:00:00Z", "end_ts_utc": "2025-01-01T00:00:00Z"},
            "end_ts_utc must be greater than or equal to start_ts_utc",
        ),
        (
            {"end_time_hours": 1},
            "process phase requires start_event_id, start_ts_utc, or start_time_hours",
        ),
    ],
)
def test_a_new_phase_with_an_impossible_interval_is_refused_and_not_stored(
    requires_postgres, client, monkeypatch, bounds, message
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("reversed phase")

    refused = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", **bounds},
        headers=_headers(f"reversed-{uuid4()}"),
    )

    assert (refused.status_code, refused.json()) == (
        422,
        {"detail": {"code": "invalid_process_phase", "message": message}},
    )
    assert client.get(f"/api/runs/{run_id}/phases", headers=_headers()).json()["total"] == 0
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["data_revision"] == "0"


def test_an_event_retry_with_a_sent_default_or_another_offset_replays(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("retried event")
    key = f"event-retry-{uuid4()}"
    sent = {"event_type": "induction", "event_ts_utc": "2025-01-01T08:00:00Z"}

    first = client.post(f"/api/runs/{run_id}/events", json=sent, headers=_headers(key))
    assert first.status_code == 201, first.text

    for retry in (
        {**sent, "time_source": "manual"},
        {**sent, "event_ts_utc": "2025-01-01T10:00:00+02:00"},
    ):
        replay = client.post(f"/api/runs/{run_id}/events", json=retry, headers=_headers(key))
        assert replay.status_code == 201, replay.text
        assert replay.headers[REPLAYED_HEADER] == "true"
        assert replay.json()["receipt_id"] == first.json()["receipt_id"]

    changed = client.post(
        f"/api/runs/{run_id}/events", json={**sent, "event_type": "feed"}, headers=_headers(key)
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["detail"]["code"] == "idempotency_key_mismatch"
    events = client.get(f"/api/runs/{run_id}/events", headers=_headers()).json()["events"]
    assert [event["event_type"] for event in events] == ["induction"]


def test_a_phase_edit_retry_with_another_offset_replays_and_a_sent_null_is_another_edit(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("retried phase edit")
    phase = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "batch", "start_ts_utc": "2025-01-01T08:00:00Z"},
        headers=_headers(f"phase-{uuid4()}"),
    )
    assert phase.status_code == 201, phase.text
    path = f"/api/runs/{run_id}/phases/{phase.json()['result']['id']}"
    key = f"phase-edit-{uuid4()}"
    sent = {"end_ts_utc": "2025-01-02T08:00:00Z"}

    first = client.put(path, json=sent, headers=_headers(key))
    assert first.status_code == 200, first.text
    replay = client.put(
        path, json={"end_ts_utc": "2025-01-02T09:00:00+01:00"}, headers=_headers(key)
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"

    cleared = client.put(path, json={**sent, "description": None}, headers=_headers(key))
    assert cleared.status_code == 409, cleared.text
    assert cleared.json()["detail"]["code"] == "idempotency_key_mismatch"


def test_a_rename_trims_the_name_and_audits_the_whole_patchable_row(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("Fed-batch 12")

    renamed = client.patch(
        f"/api/runs/{run_id}",
        json={"name": "  Fed-batch 12 (corrected)  ", "description": None},
        headers=_headers(f"trim-{uuid4()}"),
    )

    assert renamed.status_code == 200, renamed.text
    detail = client.get(f"/api/runs/{run_id}", headers=_headers()).json()
    assert (detail["name"], detail["description"]) == ("Fed-batch 12 (corrected)", None)
    (audit,) = _audit_entries(run_id, "update")
    assert audit.before_json["name"] == "Fed-batch 12"
    assert audit.after_json["name"] == "Fed-batch 12 (corrected)"
    assert audit.before_json["status"] == audit.after_json["status"] == "completed"
    assert {"name", "description", "status"} <= set(audit.before_json) <= set(audit.after_json)


def test_an_update_whose_audit_payload_is_over_the_cap_commits_with_a_truncated_audit_row(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("long description")
    description = "x" * 20_000

    response = client.patch(
        f"/api/runs/{run_id}",
        json={"description": description},
        headers=_headers(f"long-{uuid4()}"),
    )

    assert response.status_code == 200, response.text
    assert client.get(f"/api/runs/{run_id}", headers=_headers()).json()["description"] == (
        description
    )
    (audit,) = _audit_entries(run_id, "update")
    assert audit.after_json["_truncated"] is True
    assert audit.after_json["original_length"] > 20_000
    assert audit.before_json["description"] is None


def test_each_audit_row_of_a_command_names_its_receipt_and_the_caller(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("attributed")

    renamed = client.patch(
        f"/api/runs/{run_id}", json={"name": "attributed rename"}, headers=_headers(str(uuid4()))
    )

    assert renamed.status_code == 200, renamed.text
    with SessionLocal() as db:
        rows = db.execute(
            select(AuditLog.target_id, AuditLog.action, AuditLog.principal_id).where(
                AuditLog.receipt_id == UUID(renamed.json()["receipt_id"])
            )
        ).all()
    assert rows == [(str(run_id), "update", ingest_principal(API_KEY, "admin").id)]


def test_a_rename_that_changes_nothing_is_accepted_and_not_audited(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = _run("unchanged")

    same = client.patch(
        f"/api/runs/{run_id}", json={"name": "unchanged"}, headers=_headers(f"same-{uuid4()}")
    )

    assert same.status_code == 200, same.text
    assert same.json()["result"]["data_revision"] == "0"
    assert _audit_rows(run_id, "update") == 0


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_a_malformed_run_id_is_the_same_generic_not_found(
    requires_postgres, client, monkeypatch, method
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    before = _receipts("run.update") + _receipts("run.archive")
    send = client.patch if method == "patch" else client.delete
    body = {"json": {"name": "probe"}} if method == "patch" else {}

    response = send("/api/runs/not-a-uuid", headers=_headers(f"bad-{uuid4()}"), **body)

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _receipts("run.update") + _receipts("run.archive") == before
