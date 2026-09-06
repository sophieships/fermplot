"""PostgreSQL coverage for the default and diagnostic run-data quality reads."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from tests.scientific_read_fixtures import establish_scientific_read_fixture
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run


METRIC_CODE = "quality_default_alpha"
INVALIDATED_METRIC_CODE = "quality_default_invalidated"
MAX_POINTS = 10
BAD_TIME_HOURS = 5.5
BAD_VALUE = 1_000_000.0
SUSPECT_TIME_HOURS = 3.5

# The retained selection is the contract's floor arithmetic applied by hand to each
# quality set, so a filter applied after bucketing cannot reproduce it.
_GOOD_HOURS = [float(hour) for hour in range(12)]
DEFAULT_TIMES = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 7.0, 8.0, 10.0, 11.0]
DIAGNOSTIC_TIMES = [0.0, 1.0, 3.0, 3.5, 5.0, 5.5, 6.0, 8.0, 10.0, 11.0]


def _seed_quality_rows(database_url: str) -> str:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code=METRIC_CODE,
                name="Quality Default Alpha",
                current_version=1,
            )
            invalidated = MeasurementType(
                id=uuid4(),
                code=INVALIDATED_METRIC_CODE,
                name="Quality Default Invalidated",
                current_version=1,
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Quality Default Matrix",
                status="completed",
            )
            db.add_all([metric, invalidated, run])
            db.flush()

            rows = [(metric.id, hour, hour, "good") for hour in _GOOD_HOURS]
            rows.append((metric.id, SUSPECT_TIME_HOURS, SUSPECT_TIME_HOURS, "suspect"))
            rows.append((metric.id, BAD_TIME_HOURS, BAD_VALUE, "bad"))
            rows.extend((invalidated.id, hour, hour, "bad") for hour in (0.0, 1.0))
            db.add_all(
                Measurement(
                    id=UUID(f"eeeeeeee-eeee-4eee-8eee-{index:012d}"),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric_id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality=quality,
                    value_numeric=value,
                )
                for index, (metric_id, time_hours, value, quality) in enumerate(rows, start=1)
            )
            db.flush()
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            return str(run.id)
    finally:
        engine.dispose()


def _variables(payload: dict) -> dict[str, dict]:
    return {variable["variable_name"]: variable for variable in payload["variables"]}


@pytest.mark.integration
def test_default_run_data_read_excludes_bad_before_reduction(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id = _seed_quality_rows(guarded_database.database_url)
    path = f"/api/runs/{run_id}/data?series_representation=acquisition-v1"

    with TestClient(app) as client:
        default = client.get(
            path, params={"series_representation": "acquisition-v1", "max_points": MAX_POINTS}
        )
        diagnostic = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "max_points": MAX_POINTS,
                "quality": "good,suspect,bad",
            },
        )

    assert default.status_code == 200, default.text
    default_body = default.json()
    assert default_body["quality_filter"] == ["good", "suspect"]
    exclusions = sorted(default_body["quality_exclusions"], key=lambda row: row["variable_name"])
    assert exclusions[0] == {
        "descriptor": exclusions[0]["descriptor"],
        "run_id": run_id,
        "variable_name": METRIC_CODE,
        "unit": None,
        "quality": "bad",
        "count": 1,
    }
    default_variable = _variables(default_body)[METRIC_CODE]
    assert default_variable["times"] == DEFAULT_TIMES
    assert default_variable["values"] == DEFAULT_TIMES
    assert default_variable["qualities"] == ["good"] * len(DEFAULT_TIMES)
    assert default_variable["original_point_count"] == len(_GOOD_HOURS) + 1
    assert max(default_variable["values"]) == 11.0
    assert BAD_VALUE not in default_variable["values"]

    assert diagnostic.status_code == 200, diagnostic.text
    diagnostic_body = diagnostic.json()
    assert diagnostic_body["quality_filter"] == ["good", "suspect", "bad"]
    assert diagnostic_body["quality_exclusions"] == []
    diagnostic_variable = _variables(diagnostic_body)[METRIC_CODE]
    assert diagnostic_variable["times"] == DIAGNOSTIC_TIMES
    assert diagnostic_variable["original_point_count"] == len(_GOOD_HOURS) + 2
    bad_index = diagnostic_variable["times"].index(BAD_TIME_HOURS)
    assert diagnostic_variable["values"][bad_index] == BAD_VALUE
    assert diagnostic_variable["qualities"][bad_index] == "bad"
    suspect_index = diagnostic_variable["times"].index(SUSPECT_TIME_HOURS)
    assert diagnostic_variable["qualities"][suspect_index] == "suspect"

    # A metric whose every row is invalidated has no default series at all; the
    # diagnostic read is the only place its name and its points appear.
    assert INVALIDATED_METRIC_CODE not in _variables(default_body)
    assert exclusions[1] == {
        "descriptor": exclusions[1]["descriptor"],
        "run_id": run_id,
        "variable_name": INVALIDATED_METRIC_CODE,
        "unit": None,
        "quality": "bad",
        "count": 2,
    }
    invalidated_variable = _variables(diagnostic_body)[INVALIDATED_METRIC_CODE]
    assert invalidated_variable["times"] == [0.0, 1.0]
    assert invalidated_variable["qualities"] == ["bad", "bad"]


@pytest.mark.integration
def test_default_comparison_read_excludes_bad(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id = _seed_quality_rows(guarded_database.database_url)
    body = {
        "series_representation": "acquisition-v1",
        "run_ids": [run_id],
        "metrics": [METRIC_CODE],
        "max_points_per_series": MAX_POINTS,
    }

    with TestClient(app) as client:
        default = client.post("/api/runs/compare", json=body)
        diagnostic = client.post(
            "/api/runs/compare",
            json={**body, "quality": ["good", "suspect", "bad"]},
        )
        empty = client.post("/api/runs/compare", json={**body, "quality": []})
        # Canonical vocabulary order, whatever order the caller named.
        reordered = client.post(
            "/api/runs/compare",
            json={**body, "quality": ["suspect", "good"]},
        )

    assert default.status_code == 200, default.text
    default_body = default.json()
    # The applied set, not the echoed request: `request.quality` is null on a default read.
    assert default_body["request"]["quality"] is None
    assert default_body["quality_filter"] == ["good", "suspect"]
    exclusions = sorted(default_body["quality_exclusions"], key=lambda row: row["variable_name"])
    assert exclusions[0] == {
        "descriptor": exclusions[0]["descriptor"],
        "run_id": run_id,
        "variable_name": METRIC_CODE,
        "unit": None,
        "quality": "bad",
        "count": 1,
    }
    default_series = default_body["series"][0]
    assert [point["time_hours"] for point in default_series["points"]] == DEFAULT_TIMES
    assert {point["quality"] for point in default_series["points"]} == {"good"}
    assert default_series["original_point_count"] == len(_GOOD_HOURS) + 1

    assert diagnostic.status_code == 200, diagnostic.text
    diagnostic_body = diagnostic.json()
    assert diagnostic_body["quality_filter"] == ["good", "suspect", "bad"]
    assert diagnostic_body["quality_exclusions"] == []
    diagnostic_series = diagnostic_body["series"][0]
    assert [point["time_hours"] for point in diagnostic_series["points"]] == DIAGNOSTIC_TIMES
    assert diagnostic_series["original_point_count"] == len(_GOOD_HOURS) + 2
    bad_point = next(
        point for point in diagnostic_series["points"] if point["time_hours"] == BAD_TIME_HOURS
    )
    assert bad_point["quality"] == "bad"
    assert bad_point["value"] == BAD_VALUE

    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["quality_filter"] == ["good", "suspect"]

    # An empty set is a malformed request, not "every quality": it must never fall
    # through to the default and never reach the selector as `quality IN ()`.
    assert empty.status_code == 422, empty.text
