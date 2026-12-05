"""PostgreSQL coverage for the single coordinate frame of an event-anchored comparison."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.main import app
from app.models.domain import RunEvent
from tests.scientific_query_fixtures import (
    ANCHOR,
    BASE_TS,
    ComparisonFrameCohort,
    compare_cohort,
    seed_comparison_cohort,
    seed_comparison_event_run,
)
from tests.scientific_query_fixtures import (
    compare_env as compare_env,
)

CALENDAR_SHIFT = timedelta(days=37, hours=5, minutes=13)
FILE_FRAME_SHIFT = 9.0


def _curves(payload: dict) -> str:
    """Series JSON without the run, its identifiers, timestamps or observation origins."""
    curves = [
        {
            key: value
            for key, value in series.items()
            if key
            not in {
                "run_id",
                "series_id",
                "acquisition_id",
                "descriptor",
                "timestamps",
                "observation_origins",
            }
        }
        for series in payload["series"]
    ]
    return json.dumps(curves, sort_keys=True)


def _missing(payload: dict) -> list[tuple[str, str]]:
    return [(entry["run_id"], entry["reason"]) for entry in payload["missing_series"]]


def _missing_roles(cohort: ComparisonFrameCohort, payload: dict) -> list[tuple[str, str]]:
    """Exclusions as (role, reason) pairs, so two separately seeded cohorts compare."""
    roles = {
        cohort.anchored: "anchored",
        cohort.no_anchor: "no_anchor",
        cohort.partial: "partial",
        cohort.declared_partial: "declared_partial",
        cohort.projected: "projected",
    }
    return [(roles[entry["run_id"]], entry["reason"]) for entry in payload["missing_series"]]


@pytest.mark.integration
def test_shifting_the_calendar_and_the_file_frame_leaves_curves_identical(
    guarded_database,
    compare_env,
):
    base = seed_comparison_cohort(guarded_database.database_url, timedelta(0))
    # Two independent moves in one cohort: every instant is CALENDAR_SHIFT later, and the
    # rows that carry no instant are FILE_FRAME_SHIFT further into their own file's frame.
    # An anchored curve is built from persisted instants alone, so neither move reaches it,
    # and a per-point fallback onto the file frame would show up as a moved curve (#638).
    shifted = seed_comparison_cohort(
        guarded_database.database_url, CALENDAR_SHIFT, file_hours_offset=FILE_FRAME_SHIFT
    )
    base_ids = [base.anchored, base.no_anchor, base.partial, base.declared_partial, base.projected]
    shifted_ids = [
        shifted.anchored,
        shifted.no_anchor,
        shifted.partial,
        shifted.declared_partial,
        shifted.projected,
    ]

    with TestClient(app) as client:
        base_response = compare_cohort(client, base_ids)
        shifted_response = compare_cohort(client, shifted_ids)

    assert base_response.status_code == 200, base_response.text
    assert shifted_response.status_code == 200, shifted_response.text
    base_body = base_response.json()
    shifted_body = shifted_response.json()
    assert _curves(base_body) == _curves(shifted_body)
    assert [series["frame"] for series in base_body["series"]] == [
        "anchor_relative",
        "anchor_relative",
    ]
    # The exclusions are part of the invariant: a shifted calendar drops the same runs, in order.
    assert _missing_roles(base, base_body) == _missing_roles(shifted, shifted_body)
    assert _missing_roles(base, base_body) == [
        ("no_anchor", "missing_anchor"),
        ("partial", "missing_absolute_timestamps"),
        ("declared_partial", "missing_absolute_timestamps"),
    ]


@pytest.mark.integration
def test_a_run_without_the_anchor_is_excluded_with_a_reason(guarded_database, compare_env):
    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = compare_cohort(client, [cohort.anchored, cohort.no_anchor])

    assert response.status_code == 200, response.text
    body = response.json()
    assert [series["run_id"] for series in body["series"]] == [cohort.anchored]
    assert _missing(body) == [(cohort.no_anchor, "missing_anchor")]
    assert [warning["code"] for warning in body["warnings"]] == ["missing_anchor"]


@pytest.mark.integration
def test_the_earliest_timestamped_anchor_event_sets_the_frame(guarded_database, compare_env):
    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))
    earliest = BASE_TS + timedelta(hours=1)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            events = [
                RunEvent(
                    id=uuid4(),
                    run_id=cohort.no_anchor,
                    event_type=ANCHOR,
                    event_ts_utc=event_ts,
                    time_source="manual",
                )
                for event_ts in (None, earliest + timedelta(minutes=30), earliest)
            ]
            for event in events:
                db.add(event)
                db.flush()
            db.commit()
            earliest_id = str(events[-1].id)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = compare_cohort(client, [cohort.no_anchor])

    assert response.status_code == 200, response.text
    [series] = response.json()["series"]
    assert series["descriptor"]["view"]["anchor_event_id"] == earliest_id
    assert series["times"] == [1.0]


@pytest.mark.integration
def test_partial_timestamps_without_an_origin_exclude_the_whole_series(
    guarded_database,
    compare_env,
):
    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = compare_cohort(client, [cohort.partial])
        strict = compare_cohort(client, [cohort.partial], compatibility_mode="strict")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["series"] == []
    assert _missing(body) == [(cohort.partial, "missing_absolute_timestamps")]

    assert strict.status_code == 422, strict.text
    assert strict.json()["detail"]["warnings"][0]["code"] == "missing_absolute_timestamps"


@pytest.mark.integration
def test_projected_rows_align_and_a_null_timestamp_excludes_the_series(
    guarded_database,
    compare_env,
):
    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = compare_cohort(client, [cohort.projected, cohort.declared_partial])

    assert response.status_code == 200, response.text
    body = response.json()
    series = body["series"][0]
    assert [item["run_id"] for item in body["series"]] == [cohort.projected]
    assert series["frame"] == "anchor_relative"
    assert series["anchor_event_type"] == ANCHOR
    # Both rows carry a persisted ts_utc, the second written when the declared origin
    # projected the run's relative-frame rows at ingestion; the anchor is one hour in.
    assert series["times"] == [1.0, 5.0]
    assert _missing(body) == [(cohort.declared_partial, "missing_absolute_timestamps")]


def _only_series(run_id: str) -> dict:
    with TestClient(app) as client:
        response = compare_cohort(client, [run_id])
    assert response.status_code == 200, response.text
    (series,) = response.json()["series"]
    return series


@pytest.mark.integration
def test_the_anchor_is_the_earliest_timed_event_of_any_case(guarded_database, compare_env):
    run_id, (_, timed_id) = seed_comparison_event_run(
        guarded_database.database_url, [(ANCHOR, None), ("Inoculation", 2.0)], [2.0, 5.0]
    )

    series = _only_series(run_id)

    view = series["descriptor"]["view"]
    assert view["anchor_event_id"] == str(timed_id)
    assert datetime.fromisoformat(view["anchor_ts_utc"]) == datetime(
        2026, 5, 1, 14, tzinfo=timezone.utc
    )
    assert series["times"] == [0.0, 3.0]


@pytest.mark.integration
def test_temperature_shift_uses_the_first_timed_event_and_breaks_exact_ties_by_id(
    guarded_database, compare_env
):
    run_id, (_, _, first, second) = seed_comparison_event_run(
        guarded_database.database_url,
        [
            ("temperature_shift", None),
            ("temperature_shift", 180),
            (" Temperature_Shift ", 168),
            ("temperature_shift", 168),
        ],
        [168.0, 180.0],
    )
    with TestClient(app) as client:
        response = compare_cohort(client, [run_id], event_anchor="temperature_shift")

    assert response.status_code == 200, response.text
    body = response.json()
    [series] = body["series"]
    assert series["times"] == [0.0, 12.0]
    assert series["source_time_hours"] == [168.0, 180.0]
    assert body["event_alignment"] == {
        "rule": "earliest_timed_event",
        "anchors": [
            {
                "run_id": run_id,
                "event_type": "temperature_shift",
                "status": "found",
                "event_id": str(min(first, second)),
                "event_ts_utc": "2026-05-08T12:00:00Z",
            }
        ],
    }


@pytest.mark.integration
@pytest.mark.parametrize("stored_type", [" Inoculation ", "\tInoculation"])
def test_an_anchor_stored_with_padding_still_anchors_the_run(
    guarded_database, compare_env, stored_type
):
    run_id, (anchor_id,) = seed_comparison_event_run(
        guarded_database.database_url, [(stored_type, 3.0)], [3.0, 7.0]
    )

    series = _only_series(run_id)

    view = series["descriptor"]["view"]
    assert view["anchor_event_id"] == str(anchor_id)
    assert datetime.fromisoformat(view["anchor_ts_utc"]) == datetime(
        2026, 5, 1, 15, tzinfo=timezone.utc
    )
    assert series["times"] == [0.0, 4.0]
