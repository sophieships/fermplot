"""One stored run duration, read the same way by the list, its sort, comparison and run detail."""

import pytest

from app.core.digests import sha256_hex
from app.db.database import SessionLocal
from app.models.domain import Run
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration

RELATIVE_CSV = "Time (h),Glucose (g/L)\n5,1.0\n20,2.0\n48,3.0\n60,4.0\n"


def _timestamp_csv(end: str) -> str:
    return f"Timestamp,Glucose (g/L)\n2025-01-01T00:00:00Z,1.0\n{end},3.0\n"


def test_a_run_without_an_origin_lasts_until_its_last_good_or_suspect_hour(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    day_run = create_run("Timed for a day")
    three_day_run = create_run("Timed for three days")
    relative_run = create_run("Relative hours only")
    ingest(client, auth, "day.csv", _timestamp_csv("2025-01-02T00:00:00Z"), day_run)
    ingest(client, auth, "three-days.csv", _timestamp_csv("2025-01-04T00:00:00Z"), three_day_run)
    relative_source = ingest(client, auth, "relative.csv", RELATIVE_CSV, relative_run)[
        "data_source_id"
    ]

    with SessionLocal() as db:
        relative = db.get_one(Run, relative_run)
        assert (relative.origin_ts_utc, relative.run_end_ts_utc) == (None, None)
        assert relative.duration_hours == 60.0

    actions = {}
    for route, row_index in (("mark-suspect", 2), ("mark-invalid", 3)):
        point = {
            "data_source_id": relative_source,
            "column_name": "Glucose (g/L)",
            "row_index": row_index,
        }
        response = client.post(
            f"/api/curation/measurements/{route}",
            json={"points": [point], "reason": "Probe drift", "change_reason": "data_curation"},
            headers=keyed(headers),
        )
        assert response.status_code == 200, response.text
        actions[route] = response.json()["id"]

    listing = client.get("/api/runs", headers=headers)
    assert listing.status_code == 200, listing.text
    listed = {run["id"]: run["duration_hours"] for run in listing.json()["runs"]}
    assert (listed[day_run], listed[relative_run], listed[three_day_run]) == (24.0, 48.0, 72.0)

    for order, expected in (
        ("asc", [day_run, relative_run, three_day_run]),
        ("desc", [three_day_run, relative_run, day_run]),
    ):
        ordered = client.get(
            "/api/runs", params={"sort": "duration_hours", "order": order}, headers=headers
        )
        assert ordered.status_code == 200, ordered.text
        assert [run["id"] for run in ordered.json()["runs"] if run["id"] in listed] == expected

    detail = client.get(f"/api/runs/{relative_run}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["duration_hours"] == 48.0

    compared = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [relative_run, day_run],
            "metrics": ["glucose"],
        },
        headers=headers,
    )
    assert compared.status_code == 200, compared.text
    summaries = {run["id"]: run["duration_hours"] for run in compared.json()["runs"]}
    assert summaries == {relative_run: 48.0, day_run: 24.0}

    reversed_invalid = client.post(
        f"/api/curation/actions/{actions['mark-invalid']}/reverse",
        json={"reason": "Probe was fine", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert reversed_invalid.status_code == 200, reversed_invalid.text
    restored = client.get(f"/api/runs/{relative_run}", headers=headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["duration_hours"] == 60.0


def test_a_run_detail_cached_before_the_duration_existed_is_sent_again(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Cached before the duration")
    ingest(client, auth, "relative.csv", RELATIVE_CSV, run_id)
    fingerprint = client.get(f"/api/runs/{run_id}", headers=headers).json()["catalog_fingerprint"]
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        identity = f"{run.id}:{run.data_revision}:{run.updated_at.isoformat()}:{fingerprint}"
    pre_deploy_etag = f'"{sha256_hex(identity.encode())}"'

    detail = client.get(
        f"/api/runs/{run_id}", headers={**headers, "If-None-Match": pre_deploy_etag}
    )

    assert detail.status_code == 200, detail.text
    assert detail.json()["duration_hours"] == 60.0


def _duration(client, headers, run_id: str) -> float | None:
    detail = client.get(f"/api/runs/{run_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    return detail.json()["duration_hours"]


def _declare_origin(client, headers, run_id: str, origin: str) -> None:
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": origin, "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert response.status_code == 200, response.text


def test_a_declared_origin_counts_the_points_of_every_quality(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Declared after an invalid point")
    source = ingest(client, auth, "relative.csv", RELATIVE_CSV, run_id)["data_source_id"]
    _mark_invalid(client, headers, source, 3)
    assert _duration(client, headers, run_id) == 48.0

    _declare_origin(client, headers, run_id, "2025-01-01T00:00:00+00:00")

    assert _duration(client, headers, run_id) == 60.0
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).run_end_ts_utc.isoformat() == "2025-01-03T12:00:00+00:00"


def test_a_run_whose_points_all_precede_0_h_has_no_duration(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    relative_run = create_run("Negative hours only")
    timed_run = create_run("Declared after its data")
    ingest(client, auth, "negative.csv", "Time (h),Glucose (g/L)\n-3,1.0\n", relative_run)
    ingest(client, auth, "day.csv", _timestamp_csv("2025-01-02T00:00:00Z"), timed_run)
    assert _duration(client, headers, timed_run) == 24.0

    _declare_origin(client, headers, timed_run, "2025-01-03T00:00:00+00:00")

    assert _duration(client, headers, relative_run) is None
    assert _duration(client, headers, timed_run) is None


def _mark_invalid(client, headers, source_id: str, row_index: int) -> None:
    point = {"data_source_id": source_id, "column_name": "Glucose (g/L)", "row_index": row_index}
    response = client.post(
        "/api/curation/measurements/mark-invalid",
        json={"points": [point], "reason": "Drift", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert response.status_code == 200, response.text


def test_the_duration_comes_from_another_channel_when_the_longest_ends_invalid(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Longest channel ends invalid")
    longest = ingest(client, auth, "relative.csv", RELATIVE_CSV, run_id)["data_source_id"]
    shorter = ingest(
        client, auth, "shorter.csv", "Time (h),Glucose (g/L)\n7,1.5\n50,2.5\n", run_id
    )["data_source_id"]
    assert _duration(client, headers, run_id) == 60.0

    _mark_invalid(client, headers, longest, 3)
    assert _duration(client, headers, run_id) == 50.0

    _mark_invalid(client, headers, shorter, 1)
    assert _duration(client, headers, run_id) == 48.0


def test_a_run_with_an_origin_ends_at_its_latest_instant_among_channels(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Latest instant among channels")
    three_days = ingest(
        client, auth, "three-days.csv", _timestamp_csv("2025-01-04T00:00:00Z"), run_id
    )["data_source_id"]
    ingest(client, auth, "day.csv", _timestamp_csv("2025-01-02T00:00:00Z"), run_id)

    _mark_invalid(client, headers, three_days, 1)
    assert _duration(client, headers, run_id) == 72.0

    _declare_origin(client, headers, run_id, "2024-12-31T00:00:00+00:00")
    assert _duration(client, headers, run_id) == 96.0

    ingest(client, auth, "relative.csv", "Time (h),Glucose (g/L)\n5,1.0\n100,2.0\n", run_id)
    assert _duration(client, headers, run_id) == 100.0
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).run_end_ts_utc.isoformat() == "2025-01-04T04:00:00+00:00"
