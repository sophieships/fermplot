"""Run comparison returns only the requested metrics."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run


@pytest.mark.integration
def test_compare_runs_prunes_by_the_requested_metrics(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    requested_code = "mf_compare_a"
    excluded_code = "mf_compare_b"
    requested_count = 3
    from tests.scientific_read_fixtures import establish_scientific_read_fixture

    try:
        with Session(engine) as db:
            seed_development(db)
            requested_metric = MeasurementType(
                id=uuid4(), code=requested_code, name="Compare A", current_version=1
            )
            excluded_metric = MeasurementType(
                id=uuid4(), code=excluded_code, name="Compare B", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Metric Filter Comparison",
                status="completed",
            )
            db.add_all([requested_metric, excluded_metric, run])
            db.flush()
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=float(index),
                    quality="good",
                    value_numeric=value,
                )
                for metric, values in (
                    (requested_metric, (10.0, 11.0, 12.0)),
                    (excluded_metric, (20.0, 21.0)),
                )
                for index, value in enumerate(values)
            )
            db.flush()
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            run_id = str(run.id)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [run_id],
                "metrics": [requested_code],
            },
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert [metric["variable_name"] for metric in payload["metrics"]] == [requested_code]
    assert len(payload["series"]) == 1
    series = payload["series"][0]
    assert series["variable_name"] == requested_code
    assert len(series["times"]) == series["original_point_count"] == requested_count
    assert series["values"] == [10.0, 11.0, 12.0]
    assert excluded_code not in response.text


@pytest.mark.integration
@pytest.mark.parametrize(
    ("metrics", "message"),
    [
        (["glucose", ""], "metrics entries must not be blank"),
        ([" "], "metrics entries must not be blank"),
        ([], "metrics must include at least one metric when provided"),
    ],
)
def test_compare_runs_refuses_a_blank_or_empty_metric_filter(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    metrics: list[str],
    message: str,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            db.commit()
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [str(uuid4())],
                "metrics": metrics,
            },
        )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": {"code": "invalid_metric_filter", "message": message}}
