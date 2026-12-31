"""One curation action is reversed at most once, whatever the idempotency keys (#1758)."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import CurationAction
from tests.database_synchronization import wait_for_lock_waiters
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _applied_mark_invalid(client, monkeypatch, tmp_path) -> tuple[dict, str, str, str]:
    """Mark one point invalid; return the headers, source id, run id and action id."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Single reversal")
    source_id = ingest(
        client, auth, "single-reversal.csv", "Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n", run_id
    )["data_source_id"]
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    stored = listing.json()["measurements"][0]
    point = {key: stored[key] for key in ("data_source_id", "column_name", "row_index")}
    marked = client.post(
        "/api/curation/measurements/mark-invalid",
        json={"points": [point], "reason": "Probe fouling", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert marked.status_code == 200, marked.text
    return headers, source_id, run_id, marked.json()["id"]


def test_two_concurrent_reversals_with_different_keys_reverse_the_action_once(
    requires_postgres, client, monkeypatch, tmp_path
):
    headers, source_id, run_id, action_id = _applied_mark_invalid(client, monkeypatch, tmp_path)

    def reverse():
        return client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Probe was fine", "change_reason": "data_curation"},
            headers=keyed(headers),
        )

    with SessionLocal() as blocker, ThreadPoolExecutor(max_workers=2) as pool:
        blocker.execute(
            text("SELECT id FROM data_sources WHERE id = :id FOR UPDATE"), {"id": source_id}
        )
        pending = [pool.submit(reverse), pool.submit(reverse)]
        wait_for_lock_waiters(blocker, minimum_waiters=2)
        blocker.commit()
        responses = [future.result(timeout=30) for future in pending]

    assert sorted(response.status_code for response in responses) == [200, 409], [
        response.text for response in responses
    ]
    (refused,) = (response for response in responses if response.status_code == 409)
    assert refused.json()["detail"]["code"] == "curation_action_not_applied"
    with SessionLocal() as db:
        reversals = (
            db.query(CurationAction)
            .filter(CurationAction.reversed_action_id == UUID(action_id))
            .all()
        )
        original = db.get_one(CurationAction, UUID(action_id))
        assert [row.id for row in reversals] == [original.reversed_by_action_id]
        assert original.status == "reversed"
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    assert [row["curated_quality"] for row in listing.json()["measurements"]] == ["good", "good"]


def test_the_database_refuses_a_second_reversal_and_a_reverser_on_an_applied_action(
    requires_postgres, client, monkeypatch, tmp_path
):
    headers, _, _, action_id = _applied_mark_invalid(client, monkeypatch, tmp_path)
    reversed_once = client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "Probe was fine", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert reversed_once.status_code == 200, reversed_once.text

    with SessionLocal() as db:
        reversal = db.get_one(CurationAction, UUID(reversed_once.json()["id"]))
        duplicate = CurationAction(
            workspace_id=reversal.workspace_id,
            action_type="reverse_action",
            actor=reversal.actor,
            reason="Again",
            reversed_action_id=UUID(action_id),
        )
        db.add(duplicate)
        with pytest.raises(IntegrityError, match="uq_curation_actions_one_applied_reversal"):
            db.flush()
        db.rollback()

        reversal = db.get_one(CurationAction, UUID(reversed_once.json()["id"]))
        reversal.reversed_by_action_id = reversal.id
        with pytest.raises(IntegrityError, match="chk_curation_actions_reversed_by_status"):
            db.flush()
