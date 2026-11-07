"""One curation action is reversed at most once, whatever the idempotency keys (#1758)."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.domain import CurationAction, Measurement
from tests.database_synchronization import wait_for_lock_waiters
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = [pytest.mark.integration, pytest.mark.core]


def test_two_concurrent_reversals_with_different_keys_reverse_the_action_once(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Single reversal")
    source_id = ingest(
        client, api_key, "single-reversal.csv", "Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n", run_id
    )["data_source_id"]
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    measurement_id = listing.json()["measurements"][0]["measurement_id"]
    marked = client.post(
        "/api/curation/measurements/mark-invalid",
        json={"measurement_ids": [measurement_id], "reason": "Probe fouling"},
        headers=keyed(headers),
    )
    assert marked.status_code == 200, marked.text
    action_id = marked.json()["id"]

    def reverse():
        return client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Probe was fine"},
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
    with SessionLocal() as db:
        reversals = (
            db.query(CurationAction)
            .filter(CurationAction.reversed_action_id == UUID(action_id))
            .all()
        )
        original = db.get(CurationAction, UUID(action_id))
        assert [row.id for row in reversals] == [original.reversed_by_action_id]
        assert original.status == "reversed"
        assert db.get(Measurement, UUID(measurement_id)).quality == "good"
