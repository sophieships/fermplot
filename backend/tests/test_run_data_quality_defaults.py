"""PostgreSQL coverage for the default and diagnostic run-data quality reads."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run


METRIC_CODE = "quality_default_alpha"
MAX_POINTS = 10
BAD_TIME_HOURS = 5.5
BAD_VALUE = 1_000_000.0
SUSPECT_TIME_HOURS = 3.5

# Twelve good points on the hour plus one suspect and one bad reading between them. The
# retained selection below is the contract's floor arithmetic applied by hand to each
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
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Quality Default Matrix",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()

            rows = [(hour, hour, "good") for hour in _GOOD_HOURS]
            rows.append((SUSPECT_TIME_HOURS, SUSPECT_TIME_HOURS, "suspect"))
            rows.append((BAD_TIME_HOURS, BAD_VALUE, "bad"))
            db.add_all(
                Measurement(
                    id=UUID(f"eeeeeeee-eeee-4eee-8eee-{index:012d}"),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality=quality,
                    value_numeric=value,
                )
                for index, (time_hours, value, quality) in enumerate(rows, start=1)
            )
            db.commit()
            return str(run.id)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_default_run_data_read_excludes_bad_before_reduction(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id = _seed_quality_rows(guarded_database.database_url)
    path = f"/api/runs/{run_id}/data"

    with TestClient(app) as client:
        default = client.get(path, params={"max_points": MAX_POINTS})
        diagnostic = client.get(
            path,
            params={"max_points": MAX_POINTS, "quality": "good,suspect,bad"},
        )

    assert default.status_code == 200, default.text
    default_body = default.json()
    assert default_body["quality_filter"] == ["good", "suspect"]
    default_variable = default_body["variables"][0]
    assert default_variable["times"] == DEFAULT_TIMES
    assert default_variable["values"] == DEFAULT_TIMES
    assert default_variable["qualities"] == ["good"] * len(DEFAULT_TIMES)
    assert default_variable["original_point_count"] == len(_GOOD_HOURS) + 1
    assert max(default_variable["values"]) == 11.0
    assert BAD_VALUE not in default_variable["values"]

    assert diagnostic.status_code == 200, diagnostic.text
    diagnostic_body = diagnostic.json()
    assert diagnostic_body["quality_filter"] == ["good", "suspect", "bad"]
    diagnostic_variable = diagnostic_body["variables"][0]
    assert diagnostic_variable["times"] == DIAGNOSTIC_TIMES
    assert diagnostic_variable["original_point_count"] == len(_GOOD_HOURS) + 2
    bad_index = diagnostic_variable["times"].index(BAD_TIME_HOURS)
    assert diagnostic_variable["values"][bad_index] == BAD_VALUE
    assert diagnostic_variable["qualities"][bad_index] == "bad"
    suspect_index = diagnostic_variable["times"].index(SUSPECT_TIME_HOURS)
    assert diagnostic_variable["qualities"][suspect_index] == "suspect"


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

    assert default.status_code == 200, default.text
    default_series = default.json()["series"][0]
    assert [point["time_hours"] for point in default_series["points"]] == DEFAULT_TIMES
    assert {point["quality"] for point in default_series["points"]} == {"good"}
    assert default_series["original_point_count"] == len(_GOOD_HOURS) + 1

    assert diagnostic.status_code == 200, diagnostic.text
    diagnostic_series = diagnostic.json()["series"][0]
    assert [point["time_hours"] for point in diagnostic_series["points"]] == DIAGNOSTIC_TIMES
    assert diagnostic_series["original_point_count"] == len(_GOOD_HOURS) + 2
    bad_point = next(
        point for point in diagnostic_series["points"] if point["time_hours"] == BAD_TIME_HOURS
    )
    assert bad_point["quality"] == "bad"
    assert bad_point["value"] == BAD_VALUE
