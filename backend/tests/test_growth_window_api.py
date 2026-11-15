"""PostgreSQL coverage for the growth rate that recompute materializes."""

from __future__ import annotations

import math
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    DerivedMetric,
    Measurement,
    MeasurementType,
    Run,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.derived_metrics import DerivedMetricService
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


def _materialize_under_method_version(database_url: str, run_id: UUID, method_version: str) -> None:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            analysis_run = AnalysisRun(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=run_id,
                analysis_type="growth_yield_productivity_peak",
                method_version=method_version,
                input_measurement_ids=[],
                quality_filter=["good", "suspect"],
                status="completed",
            )
            db.add(analysis_run)
            db.flush()
            db.add(
                AnalysisResult(
                    id=uuid4(),
                    analysis_run_id=analysis_run.id,
                    result_type="growth_rate",
                    variable_code="growth_window_biomass",
                    variable_display_name="Growth window biomass",
                    scalar_outputs={"growth_rate": 0.9},
                    warnings=[],
                )
            )
            db.flush()
            DerivedMetricService().materialize_analysis_run(
                db, analysis_run=analysis_run, lineage_hash="0" * 64
            )
    finally:
        engine.dispose()


def test_derived_metrics_of_an_earlier_method_version_are_not_listed(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id = _seed_biomass_run(guarded_database.database_url, [1, 2, 4, 8, 16, 16, 16])
    _materialize_under_method_version(
        guarded_database.database_url, run_id, "bioprocess-calculator:v2"
    )

    with TestClient(app) as client:
        before = client.get(f"/api/runs/{run_id}/derived-metrics")
        recomputed = _recomputed_growth(client, run_id)
        after = client.get(f"/api/runs/{run_id}/derived-metrics")

    assert before.status_code == 200, before.text
    assert before.json()["metrics"] == []
    assert before.json()["computed_quality_filters"] == []
    assert after.status_code == 200, after.text
    listed = [m for m in after.json()["metrics"] if m["result_type"] == "growth_rate"]
    assert [metric["id"] for metric in listed] == [recomputed["id"]]
    assert after.json()["computed_quality_filters"] == [["good", "suspect"]]
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            stored = db.scalar(
                select(func.count())
                .select_from(DerivedMetric)
                .where(
                    DerivedMetric.run_id == run_id,
                    DerivedMetric.result_type == "growth_rate",
                )
            )
    finally:
        engine.dispose()
    assert stored == 2


def _seed_analysed_run(database_url: str, series: dict[str, list[tuple[float, float]]]) -> UUID:
    """Create a run with one metric per analysis role holding that role's ``(hour, value)`` rows."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metrics = {
                role: MeasurementType(
                    id=uuid4(),
                    code=f"finite_{role}_{uuid4().hex[:8]}",
                    name=f"Finite {role}",
                    current_version=1,
                    analysis_role=role,
                )
                for role in series
            }
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Finite readings run",
                status="completed",
            )
            db.add_all([*metrics.values(), run])
            db.flush()
            db.execute(
                insert(Measurement),
                [
                    {
                        "id": uuid4(),
                        "workspace_id": DEVELOPMENT_SANDBOX_ID,
                        "run_id": run.id,
                        "measurement_type_id": metrics[role].id,
                        "measurement_type_version": 1,
                        "quality": "good",
                        "time_hours": hour,
                        "value_numeric": value,
                        "value_condition": "nan" if math.isnan(value) else "finite",
                    }
                    for role, points in series.items()
                    for hour, value in points
                ],
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            return run.id
    finally:
        engine.dispose()


def test_a_nan_reading_leaves_the_growth_rate_and_peaks_unchanged(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    biomass = [(float(hour), 2.0**hour) for hour in range(5)] + [(5.0, 16.0), (6.0, 16.0)]
    peak = [(float(hour), 5.0 if hour in (3, 9) else 1.0) for hour in range(12)]
    finite_run = _seed_analysed_run(
        guarded_database.database_url, {"biomass": biomass, "peak": peak}
    )
    nan_run = _seed_analysed_run(
        guarded_database.database_url,
        {
            "biomass": [*biomass, (2.5, math.nan)],
            "peak": [*peak, (6.5, math.nan)],
        },
    )

    with TestClient(app) as client:
        results = []
        for run_id in (finite_run, nan_run):
            response = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
            assert response.status_code == 200, response.text
            results.append(
                {
                    metric["result_type"]: (metric["value_numeric"], metric["value_json"])
                    for metric in response.json()["metrics"]
                }
            )

    finite, with_nan = results
    assert set(finite) == {"growth_rate", "peaks"}
    assert finite["growth_rate"][0] == pytest.approx(math.log(2), rel=1e-12)
    assert finite["peaks"][1]["series_outputs"]["peak_times"] == [3.0, 9.0]
    assert with_nan == finite
