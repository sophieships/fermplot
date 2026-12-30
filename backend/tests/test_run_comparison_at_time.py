"""PostgreSQL coverage for full-resolution Compare time columns."""

from datetime import timedelta
from math import nextafter

import pytest
from fastapi.testclient import TestClient

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.main import app
from tests.scientific_query_fixtures import (
    ANCHOR,
    METRIC_CODE,
    compare_cohort,
    comparison_body,
    seed_comparison_cohort,
    seed_comparison_event_run,
)
from tests.scientific_query_fixtures import (
    compare_env as compare_env,
)


@pytest.mark.integration
def test_at_time_uses_full_resolution_and_inclusive_reading_tolerance(
    guarded_database, compare_env
):
    run_id, _ = seed_comparison_event_run(
        guarded_database.database_url, [(ANCHOR, 2.0)], list(map(float, range(20)))
    )
    with TestClient(app) as client:
        response = compare_cohort(
            client,
            [run_id],
            max_points_per_series=10,
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 7.0}],
        )
        summary_only = compare_cohort(
            client,
            [run_id],
            metrics=["od_600"],
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 7.0}],
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["series"][0]["downsampled"]
    assert 7.0 not in body["series"][0]["times"]
    [cell] = body["at_time_results"]
    assert (cell["value"], cell["requested_hours"], cell["observation_hours"]) == (0.5, 7.0, 7.0)
    assert cell["distance_hours"] == 0.0
    assert summary_only.status_code == 200, summary_only.text
    assert summary_only.json()["series"] == []
    assert summary_only.json()["at_time_results"] == [cell]

    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))
    with TestClient(app) as client:
        response = compare_cohort(
            client,
            [cohort.anchored],
            at_times=[
                {"metric_code": METRIC_CODE, "requested_hours": hours}
                for hours in (3.0, nextafter(3.0, 4.0), 1.0)
            ],
        )

    assert response.status_code == 200, response.text
    boundary, outside, tied = response.json()["at_time_results"]
    assert (boundary["value"], boundary["requested_hours"], boundary["observation_hours"]) == (
        1.5,
        3.0,
        2.0,
    )
    assert boundary["distance_hours"] == 1.0
    assert (outside["value"], outside["observation_hours"]) == (None, 2.0)
    assert outside["distance_hours"] > 1.0
    assert [cell["reason"] for cell in (boundary, outside, tied)] == [
        None,
        "out_of_tolerance",
        "tie",
    ]
    assert (tied["value"], tied["tie_count"], tied["distance_hours"]) == (None, 2, 1.0)


@pytest.mark.integration
def test_fingerprint_is_stable_and_differs_from_an_unversioned_link(guarded_database, compare_env):
    run_id, _ = seed_comparison_event_run(guarded_database.database_url, [], [1.0, 2.0])
    with TestClient(app) as client:
        body, repeated, with_cells = (
            comparison_body(compare_cohort(client, [run_id], event_anchor_kind=None, **changes))
            for changes in (
                {},
                {},
                {"at_times": [{"metric_code": METRIC_CODE, "requested_hours": 1.0}]},
            )
        )
        [revision] = body["input_revisions"]
        pinned = comparison_body(
            compare_cohort(
                client,
                [run_id],
                event_anchor_kind=None,
                expected_revisions=[
                    {"run_id": run_id, "expected_data_revision": revision["data_revision"]}
                ],
                expected_catalog_fingerprint=body["catalog_fingerprint"],
            )
        )

    unversioned = {
        "representation": "scientific-dataset-v2",
        "series_representation": body["series_representation"],
        "request": {
            key: value
            for key, value in body["request"].items()
            if key not in {"expected_revisions", "expected_catalog_fingerprint"}
        },
        "input_revisions": body["input_revisions"],
        "catalog_fingerprint": body["catalog_fingerprint"],
    }
    assert body["fingerprint"] != canonical_digest(unversioned, ASCII_COMPACT)
    versioned = {**unversioned, "calculation_version": body["calculation_version"]}
    assert body["fingerprint"] == canonical_digest(versioned, ASCII_COMPACT)
    for same in (repeated, with_cells, pinned):
        assert same["fingerprint"] == body["fingerprint"]


@pytest.mark.integration
def test_at_time_names_why_an_aligned_run_has_no_reading(guarded_database, compare_env):
    cohort = seed_comparison_cohort(guarded_database.database_url, timedelta(0))
    with TestClient(app) as client:
        response = compare_cohort(
            client,
            [cohort.anchored, cohort.no_anchor, cohort.partial],
            at_times=[
                {"metric_code": code, "requested_hours": 1.0} for code in (METRIC_CODE, "od_600")
            ],
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [
        (cell["metric_code"], cell["run_id"], cell["value"], cell["reason"])
        for cell in body["at_time_results"]
    ] == [
        (METRIC_CODE, cohort.anchored, None, "tie"),
        (METRIC_CODE, cohort.no_anchor, None, "missing_anchor"),
        (METRIC_CODE, cohort.partial, None, "missing_absolute_timestamps"),
        ("od_600", cohort.anchored, None, "no_value"),
        ("od_600", cohort.no_anchor, None, "missing_anchor"),
        ("od_600", cohort.partial, None, "no_value"),
    ]


@pytest.mark.integration
def test_at_time_resolves_equal_rounded_distances_by_exact_distance(guarded_database, compare_env):
    run_id, _ = seed_comparison_event_run(
        guarded_database.database_url, [(ANCHOR, 2.0)], [1.0, 3.0]
    )
    requested = 2.0**-54
    assert abs(-1.0 - requested) == abs(1.0 - requested)

    with TestClient(app) as client:
        response = compare_cohort(
            client,
            [run_id],
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": requested}],
        )

    assert response.status_code == 200, response.text
    [cell] = response.json()["at_time_results"]
    assert (cell["value"], cell["observation_hours"], cell["tie_count"]) == (0.5, 1.0, 1)


@pytest.mark.integration
def test_at_time_uses_channel_tolerance_and_run_hours_under_clock_alignment(
    guarded_database, compare_env
):
    run_id, _ = seed_comparison_event_run(
        guarded_database.database_url, [(ANCHOR, 3.0)], [5.0, 9.0]
    )
    with TestClient(app) as client:
        response = compare_cohort(
            client,
            [run_id],
            alignment="absolute",
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": t} for t in (4.0, 3.0, 7.0)],
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["metrics"][0]["measurement_category"] == "offline_assay"
    assert body["series"][0]["times"] == [5.0, 9.0]
    accepted, outside, tied = body["at_time_results"]
    assert (accepted["value"], accepted["observation_hours"], accepted["distance_hours"]) == (
        0.5,
        5.0,
        1.0,
    )
    assert (outside["value"], outside["observation_hours"], outside["distance_hours"]) == (
        None,
        5.0,
        2.0,
    )
    assert (tied["value"], tied["tie_count"], tied["distance_hours"]) == (None, 2, 2.0)


@pytest.mark.integration
def test_at_time_rejects_excess_columns_control_characters_and_out_of_range_hours(
    guarded_database, compare_env
):
    run_id, _ = seed_comparison_event_run(guarded_database.database_url, [], [1.0])
    valid = {"metric_code": METRIC_CODE, "requested_hours": 1.0}
    with TestClient(app) as client:
        for columns in (
            [valid] * 33,
            [{**valid, "metric_code": f"{METRIC_CODE}\x00"}],
            [{**valid, "metric_code": f"{METRIC_CODE}\t"}],
            [{**valid, "metric_code": f"{METRIC_CODE}\x85"}],
            [{**valid, "requested_hours": 1_000_001.0}],
            [{**valid, "requested_hours": -1_000_001.0}],
        ):
            response = compare_cohort(client, [run_id], at_times=columns)
            assert response.status_code == 422, response.text
        response = compare_cohort(
            client,
            [run_id],
            event_anchor_kind=None,
            at_times=[
                {"metric_code": METRIC_CODE, "requested_hours": t} for t in (-1_000_000, 1_000_000)
            ]
            + [valid] * 30,
        )
    assert response.status_code == 200, response.text
    cells = response.json()["at_time_results"]
    assert len(cells) == 32
    assert [cell["distance_hours"] for cell in cells[:2]] == [1_000_001.0, 999_999.0]
