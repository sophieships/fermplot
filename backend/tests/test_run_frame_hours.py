"""Phase and sample writes store the hours of their timestamps on the run origin."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import ProcessPhase, Sample
from tests.unit_resolution_support import create_run, ingest_session, keyed

pytestmark = pytest.mark.integration

ORIGIN = datetime(2025, 1, 1, 8, tzinfo=UTC)


def _after_origin(hours: float) -> str:
    return (ORIGIN + timedelta(hours=hours)).isoformat()


PHASE_AT_3_TO_10 = {
    "phase_type": "production",
    "start_ts_utc": _after_origin(3),
    "start_time_hours": 2,
    "end_ts_utc": _after_origin(10),
    "end_time_hours": 10,
}


def _declare_origin(auth, client, run_id: str) -> None:
    declared = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": ORIGIN.isoformat(), "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert declared.status_code == 200, declared.text


def _anchored_run(auth, client, name: str) -> str:
    run_id = create_run(name)
    _declare_origin(auth, client, run_id)
    return run_id


def _hours_disagree(field: str, supplied: float, derived: float) -> dict:
    return {
        "code": "elapsed_hours_disagree",
        "field": field,
        "supplied_hours": supplied,
        "derived_hours": derived,
        "message": (
            f"{field} {supplied} disagrees with {derived} h, "
            "the hours of its timestamp after the run origin"
        ),
    }


def _phase_hours(auth, client, run_id: str) -> list[tuple[float | None, float | None]]:
    response = client.get(f"/api/runs/{run_id}/phases", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return [
        (phase["start_time_hours"], phase["end_time_hours"]) for phase in response.json()["phases"]
    ]


def _sample_hours(auth, client, sample_id: str) -> float | None:
    response = client.get(f"/api/samples/{sample_id}", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return response.json()["sample_time_hours"]


def _rows(model, run_id: str) -> int:
    with SessionLocal() as db:
        return db.query(model).filter(model.run_id == UUID(run_id)).count()


def test_a_phase_stores_the_hours_of_its_timestamps_and_refuses_others(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    unanchored = create_run("phase without origin")
    run_id = _anchored_run(auth, client, "phase hours")

    accepted = client.post(
        f"/api/runs/{unanchored}/phases",
        json=PHASE_AT_3_TO_10,
        headers=keyed({"Authorization": auth}),
    )
    refused = client.post(
        f"/api/runs/{run_id}/phases", json=PHASE_AT_3_TO_10, headers=keyed({"Authorization": auth})
    )
    backwards = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "feed", "start_ts_utc": _after_origin(3), "end_time_hours": 2},
        headers=keyed({"Authorization": auth}),
    )

    assert accepted.status_code == 201, accepted.text
    assert _phase_hours(auth, client, unanchored) == [(2.0, 10.0)]
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == _hours_disagree("start_time_hours", 2.0, 3.0)
    assert backwards.status_code == 422, backwards.text
    assert backwards.json()["detail"]["code"] == "invalid_process_phase"
    assert _rows(ProcessPhase, run_id) == 0

    stored = client.post(
        f"/api/runs/{run_id}/phases",
        json={**PHASE_AT_3_TO_10, "start_time_hours": 3},
        headers=keyed({"Authorization": auth}),
    )
    assert stored.status_code == 201, stored.text
    assert _phase_hours(auth, client, run_id) == [(3.0, 10.0)]


def test_a_phase_edit_moves_hours_with_its_timestamp_and_refuses_others(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    run_id = _anchored_run(auth, client, "phase edit hours")
    created = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", "start_ts_utc": _after_origin(3), "end_time_hours": 10},
        headers=keyed({"Authorization": auth}),
    )
    assert created.status_code == 201, created.text
    assert _phase_hours(auth, client, run_id) == [(3.0, 10.0)]
    path = f"/api/runs/{run_id}/phases/{created.json()['result']['id']}"

    refused = client.put(
        path,
        json={"start_time_hours": 4, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    moved = client.put(
        path,
        json={"start_ts_utc": _after_origin(4), "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == _hours_disagree("start_time_hours", 4.0, 3.0)
    assert moved.status_code == 200, moved.text
    assert _phase_hours(auth, client, run_id) == [(4.0, 10.0)]

    rounded = client.put(
        path,
        json={"start_time_hours": 4.0004, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert rounded.status_code == 200, rounded.text
    assert _phase_hours(auth, client, run_id) == [(4.0, 10.0)]

    at_tolerance = client.put(
        path,
        json={"start_time_hours": 4.001, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert at_tolerance.status_code == 200, at_tolerance.text
    assert _phase_hours(auth, client, run_id) == [(4.0, 10.0)]

    unstamped = client.put(
        path,
        json={"start_ts_utc": None, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert unstamped.status_code == 200, unstamped.text
    assert _phase_hours(auth, client, run_id) == [(4.0, 10.0)]

    unanchored = create_run("phase edit without origin")
    loose = client.post(
        f"/api/runs/{unanchored}/phases",
        json=PHASE_AT_3_TO_10,
        headers=keyed({"Authorization": auth}),
    )
    assert loose.status_code == 201, loose.text
    kept = client.put(
        f"/api/runs/{unanchored}/phases/{loose.json()['result']['id']}",
        json={"start_time_hours": 5, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert kept.status_code == 200, kept.text
    assert _phase_hours(auth, client, unanchored) == [(5.0, 10.0)]


def test_a_sample_stores_the_hours_of_its_timestamp_and_refuses_others(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    unanchored = create_run("sample without origin")
    run_id = _anchored_run(auth, client, "sample hours")
    disagreeing = {"sample_code": "S1", "sample_time_hours": 5, "sample_ts_utc": _after_origin(3)}

    accepted = client.post(
        f"/api/runs/{unanchored}/samples", json=disagreeing, headers=keyed({"Authorization": auth})
    )
    refused = client.post(
        f"/api/runs/{run_id}/samples", json=disagreeing, headers=keyed({"Authorization": auth})
    )

    assert accepted.status_code == 201, accepted.text
    assert _sample_hours(auth, client, accepted.json()["result"]["id"]) == 5.0
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == _hours_disagree("sample_time_hours", 5.0, 3.0)
    assert _rows(Sample, run_id) == 0

    stored = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S1", "sample_ts_utc": _after_origin(3)},
        headers=keyed({"Authorization": auth}),
    )
    assert stored.status_code == 201, stored.text
    sample_id = stored.json()["result"]["id"]
    assert _sample_hours(auth, client, sample_id) == 3.0
    _declare_origin(auth, client, run_id)
    assert _sample_hours(auth, client, sample_id) == 3.0
