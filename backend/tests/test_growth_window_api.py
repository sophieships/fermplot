"""PostgreSQL coverage for the growth rate that recompute materializes."""

from __future__ import annotations

import math
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    Measurement,
    MeasurementType,
    Run,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.scientific_methods import (
    Observation,
    ResolvedAcquisition,
    RunEvaluationInput,
    evaluate,
)
from tests.scientific_read_fixtures import establish_scientific_read_fixture

pytestmark = pytest.mark.integration


def _seed_biomass_run(database_url: str, values: list[float]) -> UUID:
    """Create a run whose biomass is ``values`` at hours 0, 1, 2, ..."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            biomass = MeasurementType(
                id=uuid4(),
                code=f"growth_window_biomass_{uuid4().hex[:8]}",
                name="Growth window biomass",
                current_version=1,
                analysis_role="biomass",
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Growth window run",
                status="completed",
            )
            db.add_all([biomass, run])
            db.flush()
            db.execute(
                insert(Measurement),
                [
                    {
                        "id": uuid4(),
                        "workspace_id": DEVELOPMENT_SANDBOX_ID,
                        "run_id": run.id,
                        "measurement_type_id": biomass.id,
                        "measurement_type_version": 1,
                        "quality": "good",
                        "time_hours": float(hour),
                        "value_numeric": float(value),
                    }
                    for hour, value in enumerate(values)
                ],
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            return run.id
    finally:
        engine.dispose()


def _recomputed_growth(client: TestClient, run_id: UUID) -> dict:
    response = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
    assert response.status_code == 200, response.text
    (growth,) = [
        metric for metric in response.json()["metrics"] if metric["result_type"] == "growth_rate"
    ]
    return growth


def _rate_v1(values: list[float], start_hours: float, end_hours: float):
    """Evaluate ``rate:v1`` log-linear over the interval, independently of analysis."""
    identity = uuid4()
    basis = {"unit_id": str(identity), "dimensionless": False}
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": str(identity), "source_kind": "measurements"},
            "selection": {
                "window": {"kind": "interval", "start_hours": start_hours, "end_hours": end_hours}
            },
            "calculation": {
                "method": "rate:v1",
                "parameters": {"fit": "log_linear", "input_basis": basis},
            },
            "output": basis,
        }
    )
    return evaluate(
        spec,
        RunEvaluationInput(
            run_id=identity,
            acquisition=ResolvedAcquisition(identity),
            values_unit_id=identity,
            observations=[
                Observation(
                    origin_id=str(hour),
                    acquisition_id=identity,
                    quality="good",
                    value=float(value),
                    time_hours=float(hour),
                )
                for hour, value in enumerate(values)
            ],
        ),
    )


def test_growth_rate_is_rate_v1_over_the_window_in_which_biomass_doubled(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    values = [1, 2, 4, 8, 16, 16, 16]
    run_id = _seed_biomass_run(guarded_database.database_url, values)

    with TestClient(app) as client:
        growth = _recomputed_growth(client, run_id)

    expected = _rate_v1(values, 0.0, 4.0)
    scalars = growth["value_json"]["scalar_outputs"]
    window = growth["value_json"]["window_outputs"]
    assert window["exponential_phase"] == [0.0, 4.0]
    assert growth["value_numeric"] == expected.value == pytest.approx(math.log(2), rel=1e-12)
    assert growth["unit"] == "1/h"
    assert scalars["growth_rate"] == expected.value
    assert scalars["r_squared"] == expected.fit.r_squared
    assert scalars["doubling_time"] == pytest.approx(1.0, rel=1e-12)
    assert window["diagnostics"]["rate"]["n"] == expected.fit.n == 5
    assert window["diagnostics"]["rate"]["accounting"] == {
        "quality_excluded": 0,
        "missing_value": 0,
        "untimed": 0,
        "outside_window": 2,
        "non_finite": 0,
        "nonpositive": 0,
        "included": 5,
    }
    assert growth["value_json"]["warnings"] == []


def test_growth_rate_reports_the_nonpositive_observation_the_search_excluded(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    values = [0.1 * math.exp(0.4 * min(hour, 7)) for hour in range(12)]
    values[0] = 0.0
    run_id = _seed_biomass_run(guarded_database.database_url, values)

    with TestClient(app) as client:
        growth = _recomputed_growth(client, run_id)

    window = growth["value_json"]["window_outputs"]
    assert window["exponential_phase"] == [1.0, 5.0]
    assert growth["value_numeric"] == _rate_v1(values, 1.0, 5.0).value
    assert growth["value_numeric"] == pytest.approx(0.4, rel=1e-9)
    assert window["diagnostics"]["search_nonpositive_excluded"] == 1


def test_biomass_that_never_doubles_reports_no_growth_rate(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id = _seed_biomass_run(
        guarded_database.database_url, [1.0, 1.02, 0.99, 1.01, 1.0, 1.03, 0.98, 1.0]
    )

    with TestClient(app) as client:
        growth = _recomputed_growth(client, run_id)

    assert growth["value_numeric"] is None
    assert growth["value_json"]["scalar_outputs"]["r_squared"] is None
    assert growth["value_json"]["scalar_outputs"]["doubling_time"] is None
    assert growth["value_json"]["window_outputs"]["exponential_phase"] == [None, None]
    assert [warning["code"] for warning in growth["value_json"]["warnings"]] == [
        "no_exponential_window"
    ]
