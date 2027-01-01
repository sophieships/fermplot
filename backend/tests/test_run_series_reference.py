"""Independently calculated values for the run and comparison HTTP reads."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import MeasurementType, Run
from tests.scientific_read_fixtures import FixtureReading, establish_scientific_read_fixture

pytestmark = [pytest.mark.integration, pytest.mark.reference, pytest.mark.core]


def test_plot_reduction_preserves_sparse_samples_and_summarizes_the_full_series(
    development_db, api_client
):
    db = development_db
    first, second = [
        Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name=name,
            status="completed",
            data_revision=revision,
        )
        for name, revision in [("First", 7), ("Second", 11)]
    ]
    dense, sparse = [
        MeasurementType(id=uuid4(), code=code, name=code, current_version=1)
        for code in ("dense_probe", "sparse_probe")
    ]
    db.add_all([second, first, dense, sparse])
    db.flush()
    # The spike at hour 24 makes the full mean (0 + ... + 23 + 48) / 25 = 12.96.
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    readings = [
        FixtureReading(
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            run_id=run.id,
            measurement_type_id=metric.id,
            time_hours=hour,
            ts_utc=None if hour == 3 else origin + timedelta(hours=hour),
            value_numeric=value,
        )
        for run, metric, points in [
            (first, dense, [*enumerate(range(24)), (24, 48)]),
            (first, sparse, [(0.5, 0.8), (19.5, 1.2)]),
            (second, dense, [(0, 4), (2, 6)]),
        ]
        for hour, value in points
    ]
    establish_scientific_read_fixture(db, readings=readings)
    a, b = str(first.id), str(second.id)
    db.commit()
    client = api_client()
    params = {"series_representation": "acquisition-v2"}
    detail = client.get(f"/api/runs/{a}/data", params={**params, "max_points": 10})
    comparison = client.post(
        "/api/runs/compare", json={**params, "run_ids": [a, b], "max_points_per_series": 10}
    )
    assert detail.status_code == comparison.status_code == 200
    data, result = detail.json(), comparison.json()
    assert data["run_id"] == a
    assert data["downsampled"] and data["downsample_method"] == "minmax"
    assert data["unified_time"] == [0, 0.5, 1, 5, 6, 11, 12, 17, 18, 19.5, 23, 24]
    assert detail.headers["cache-control"] == "private, no-store"
    assert {"authorization", "cookie", "x-workspace-id"} <= {
        v.strip().lower() for v in detail.headers["vary"].split(",")
    }

    assert result["input_revisions"] == [
        {"run_id": a, "data_revision": "7"},
        {"run_id": b, "data_revision": "11"},
    ]
    assert [r["id"] for r in result["runs"]] == [a, b]
    assert result["alignment"]["mode"] == "relative"
    assert result["alignment"]["interpolation"] == "none"
    assert result["alignment"]["x_field"] == "times"
    assert [(row["run_id"], row["variable_name"]) for row in result["series"]] == [
        (a, "dense_probe"),
        (a, "sparse_probe"),
        (b, "dense_probe"),
    ]
    missing_sparse = [
        {
            "run_id": b,
            "variable_name": "sparse_probe",
            "reason": "no_numeric_measurements",
            "descriptor": None,
        }
    ]
    assert result["missing_series"] == missing_sparse
    assert [warning["code"] for warning in result["warnings"]] == ["series_downsampled"]
    curve, samples, other = result["series"]
    assert other["values"] == [4, 6]
    assert curve["frame"] == "run_relative"
    assert curve["summary"] == {
        "min": 0,
        "max": 48,
        "last": 48,
        "first_hours": 0,
        "last_hours": 24,
        "min_hours": 0,
        "max_hours": 24,
        "last_tie_count": 1,
        "mean": 12.96,
    }
    variables = {v["variable_name"]: v for v in data["variables"]}
    for row in (curve, variables["dense_probe"]):
        assert row["times"] == [0, 1, 5, 6, 11, 12, 17, 18, 23, 24]
        assert row["values"] == [0, 1, 5, 6, 11, 12, 17, 18, 23, 48]
        assert row["original_point_count"] == 25
        assert row["downsampled"]
    for row in (samples, variables["sparse_probe"]):
        assert row["times"] == [0.5, 19.5]
        assert row["values"] == [0.8, 1.2]
        assert row["original_point_count"] == 2
        assert not row["downsampled"]

    # Hour 3 is absent from the reduced plot. Its missing instant still rules out alignment.
    absolute = client.post(
        "/api/runs/compare",
        json={
            **params,
            "run_ids": [a],
            "metrics": ["dense_probe"],
            "max_points_per_series": 10,
            "alignment": "absolute",
        },
    )
    assert absolute.status_code == 200, absolute.text
    body = absolute.json()
    assert body["series"] == []
    [excluded] = body["missing_series"]
    assert excluded["reason"] == "missing_absolute_timestamps"
    [warning] = body["warnings"]
    assert warning["code"] == "missing_absolute_timestamps"
    assert warning["detail"]["missing_point_count"] == 1

    absent = client.post(
        "/api/runs/compare", json={**params, "run_ids": [b], "metrics": ["sparse_probe"]}
    )
    assert absent.status_code == 200, absent.text
    filtered = absent.json()
    assert filtered["series"] == filtered["metrics"] == filtered["warnings"] == []
    assert filtered["missing_series"] == missing_sparse
