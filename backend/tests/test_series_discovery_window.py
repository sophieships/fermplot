"""Discovery counts the points a series query's hour window and phase hold."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ProcessPhase
from tests.scientific_query_fixtures import seeded_query_fixture

pytestmark = pytest.mark.integration


def test_series_metric_selection_accepts_null_and_refuses_an_empty_list(
    guarded_database, monkeypatch, api_client
):
    with seeded_query_fixture(guarded_database, monkeypatch, api_client) as queries:
        body = {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(run_id) for run_id in queries.run_ids],
        }
        refused = queries.client.post("/api/scientific-queries", json={**body, "metric_ids": []})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "invalid_scientific_query"

        admitted = queries.client.post("/api/scientific-queries", json={**body, "metric_ids": None})
        assert admitted.status_code == 200, admitted.text
        assert admitted.json()["discovered_series"] == 4


def test_discovery_counts_only_the_points_a_window_or_phase_holds(
    guarded_database, monkeypatch, api_client, subtests
):
    with seeded_query_fixture(guarded_database, monkeypatch, api_client) as queries:
        with Session(queries.engine) as db:
            db.add(
                ProcessPhase(
                    id=uuid4(),
                    run_id=queries.run_ids[0],
                    phase_type="production",
                    start_time_hours=4.0,
                    end_time_hours=5.0,
                )
            )
            db.commit()
        body = {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(run_id) for run_id in queries.run_ids],
            "metric_ids": [str(metric_id) for metric_id in queries.metric_ids],
            "point_budget": 500,
        }
        for selection, series, points in (
            ({"start_hours": 1.5, "end_hours": 3.5}, 4, 8),
            ({"start_hours": 2.2, "end_hours": 2.8}, 0, 0),
            ({"phase_filter": "production"}, 2, 4),
        ):
            with subtests.test(**selection):
                query = {**body, **selection}
                estimate = queries.client.post("/api/scientific-queries/estimate", json=query)
                assert estimate.status_code == 200, estimate.text
                counts = estimate.json()["series"]
                assert (
                    counts["discovered_series"],
                    counts["eligible_observations"],
                    counts["projected_retained_points"],
                ) == (series, points, points)
                answered = queries.client.post("/api/scientific-queries", json=query)
                assert answered.status_code == 200, answered.text
                assert answered.json()["discovered_series"] == series
                assert answered.json()["retained_point_count"] == points
