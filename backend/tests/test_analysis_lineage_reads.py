"""PostgreSQL coverage for the analysis read paths that scale with a run's measurements."""

from __future__ import annotations

import math
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import AnalysisRun, Measurement, MeasurementType, Run
from app.services import derived_metrics
from app.core.digests import canonical_sequence_digest
from app.services.derived_metrics import DerivedMetricService
from tests.scientific_read_fixtures import establish_scientific_read_fixture

pytestmark = pytest.mark.integration

RUN_ID = UUID("6b1f0c3e-0000-4000-8000-000000000001")
BIOMASS_ID = UUID("6b1f0c3e-0000-4000-8000-0000000000b1")
PH_ID = UUID("6b1f0c3e-0000-4000-8000-0000000000b2")
GOOD_BIOMASS_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a001")
SUSPECT_PH_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a002")
GOOD_PH_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a003")
ANALYSIS_ID = UUID("6b1f0c3e-0000-4000-8000-00000000c001")
SPARSE_POINTS = 25


def _seed_run(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            db.add_all(
                [
                    MeasurementType(
                        id=BIOMASS_ID,
                        code="lineage_biomass",
                        name="Biomass",
                        current_version=1,
                        analysis_role="biomass",
                    ),
                    MeasurementType(
                        id=PH_ID,
                        code="lineage_ph",
                        name="pH",
                        current_version=2,
                        analysis_role="product",
                    ),
                    Run(
                        id=RUN_ID,
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        name="Lineage hash run",
                        status="completed",
                    ),
                ]
            )
            db.flush()
            common = {"workspace_id": DEVELOPMENT_SANDBOX_ID, "run_id": RUN_ID}
            db.add_all(
                [
                    Measurement(
                        **common,
                        id=GOOD_BIOMASS_ID,
                        measurement_type_id=BIOMASS_ID,
                        measurement_type_version=1,
                        quality="good",
                        time_hours=0.5,
                        value_numeric=1.25,
                    ),
                    Measurement(
                        **common,
                        id=SUSPECT_PH_ID,
                        measurement_type_id=PH_ID,
                        measurement_type_version=2,
                        quality="suspect",
                        time_hours=1.0,
                        value_json={"reading": 6.8, "probe": "A"},
                        value_condition="invalid_lexical",
                    ),
                    Measurement(
                        **common,
                        id=GOOD_PH_ID,
                        measurement_type_id=PH_ID,
                        measurement_type_version=2,
                        quality="good",
                        time_hours=2.0,
                        value_text="7.1",
                        value_condition="invalid_lexical",
                    ),
                ]
            )
            db.flush()
            db.add(
                AnalysisRun(
                    id=ANALYSIS_ID,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=RUN_ID,
                    analysis_type="summary",
                    method_version="test-v1",
                    quality_filter=["good", "suspect"],
                    input_measurement_ids=[str(GOOD_BIOMASS_ID), str(SUSPECT_PH_ID)],
                    status="completed",
                )
            )
            db.commit()
    finally:
        engine.dispose()


def test_lineage_hash_separates_quality_filters_without_loading_measurement_rows(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    _seed_run(guarded_database.database_url)
    engine = create_engine(guarded_database.database_url)
    loaded_measurements: list[UUID] = []

    def observe_load(target: Measurement, _context) -> None:
        loaded_measurements.append(target.id)

    event.listen(Measurement, "load", observe_load)
    try:
        with Session(engine) as db:
            service = DerivedMetricService()
            hashes = [
                service.current_lineage_hash(
                    db,
                    run_id=RUN_ID,
                    quality_filter=quality_filter,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                )
                for quality_filter in (("good",), ("good", "suspect"), ("bad",), ("good",))
            ]
    finally:
        event.remove(Measurement, "load", observe_load)
        engine.dispose()

    assert loaded_measurements == []
    assert len(set(hashes[:3])) == 3
    assert hashes[3] == hashes[0]


def _seed_growth_run(database_url: str, *, dense_points: int) -> tuple[UUID, UUID, UUID]:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            biomass = MeasurementType(
                id=uuid4(),
                code="bounded_analysis_biomass",
                name="Bounded biomass",
                current_version=1,
                analysis_role="biomass",
            )
            product = MeasurementType(
                id=uuid4(),
                code="bounded_analysis_product",
                name="Bounded product",
                current_version=1,
                analysis_role="product",
            )
            dense = MeasurementType(
                id=uuid4(), code="bounded_analysis_probe", name="Probe", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Bounded analysis run",
                status="completed",
            )
            db.add_all([biomass, product, dense, run])
            db.flush()
            common = {
                "workspace_id": DEVELOPMENT_SANDBOX_ID,
                "run_id": run.id,
                "measurement_type_version": 1,
                "quality": "good",
            }
            db.execute(
                insert(Measurement),
                [
                    {
                        **common,
                        "id": uuid4(),
                        "measurement_type_id": metric.id,
                        "time_hours": float(hour),
                        "value_numeric": scale * math.exp(0.2 * hour),
                    }
                    for metric, scale in ((biomass, 0.1), (product, 0.5))
                    for hour in range(SPARSE_POINTS)
                ]
                + [
                    {
                        **common,
                        "id": uuid4(),
                        "measurement_type_id": dense.id,
                        "time_hours": index / 3600.0,
                        "value_numeric": float(index % 997),
                    }
                    for index in range(dense_points)
                ],
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            return run.id, biomass.id, product.id
    finally:
        engine.dispose()


def _derived_metrics(client: TestClient, run_id: UUID) -> list[dict]:
    response = client.get(f"/api/runs/{run_id}/derived-metrics")
    assert response.status_code == 200, response.text
    return response.json()["metrics"]


def test_recompute_and_derived_metric_reads_stay_bounded_beside_a_dense_probe(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, _biomass_id, _product_id = _seed_growth_run(
        guarded_database.database_url, dense_points=50_000
    )
    loaded_measurements: list[UUID] = []
    hashed_rows: list[int] = []

    def observe_load(target: Measurement, _context) -> None:
        loaded_measurements.append(target.id)

    def counting_digest(items, profile):
        materialized = list(items)
        hashed_rows.append(len(materialized))
        return canonical_sequence_digest(materialized, profile)

    monkeypatch.setattr(derived_metrics, "canonical_sequence_digest", counting_digest)
    event.listen(Measurement, "load", observe_load)
    try:
        with TestClient(app) as client:
            recomputed = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
            metrics = _derived_metrics(client, run_id)
    finally:
        event.remove(Measurement, "load", observe_load)

    assert recomputed.status_code == 200, recomputed.text
    assert "input_measurement_ids" not in recomputed.json()["analysis_run"]
    assert metrics
    assert not any(metric["stale"] for metric in metrics)
    assert len(loaded_measurements) <= 2 * SPARSE_POINTS
    assert hashed_rows and max(hashed_rows) <= 2 * SPARSE_POINTS + 1


def test_derived_metrics_read_stale_when_another_metric_fills_a_role(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, biomass_id, product_id = _seed_growth_run(guarded_database.database_url, dense_points=0)
    with TestClient(app) as client:
        recomputed = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
        assert recomputed.status_code == 200, recomputed.text
        assert not any(metric["stale"] for metric in _derived_metrics(client, run_id))

        engine = create_engine(guarded_database.database_url)
        try:
            with Session(engine) as db:
                db.get(MeasurementType, biomass_id).analysis_role = "product"
                db.get(MeasurementType, product_id).analysis_role = "biomass"
                db.commit()
        finally:
            engine.dispose()

        metrics = _derived_metrics(client, run_id)

    assert metrics
    assert all(metric["stale"] for metric in metrics)


def test_derived_metrics_list_every_computed_filter_past_a_page_of_newer_analysis_runs(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, _biomass_id, _product_id = _seed_growth_run(
        guarded_database.database_url, dense_points=0
    )
    with TestClient(app) as client:
        for quality in ("good,suspect", "good"):
            recomputed = client.post(
                f"/api/runs/{run_id}/derived-metrics/recompute", json={"quality": quality}
            )
            assert recomputed.status_code == 200, recomputed.text

        engine = create_engine(guarded_database.database_url)
        try:
            with Session(engine) as db:
                db.add_all(
                    AnalysisRun(
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=run_id,
                        analysis_type="summary",
                        method_version="test-v1",
                        quality_filter=["good", "suspect"],
                        status="completed",
                    )
                    for _ in range(21)
                )
                db.commit()
        finally:
            engine.dispose()

        history = client.get("/api/analysis-runs", params={"run_id": str(run_id), "limit": 20})
        listed = client.get(f"/api/runs/{run_id}/derived-metrics")

    assert history.status_code == 200, history.text
    assert history.json()["total"] == 23
    assert {row["analysis_type"] for row in history.json()["analysis_runs"]} == {"summary"}
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["requested_quality_filter"] == ["good", "suspect"]
    assert body["metrics"]
    assert body["computed_quality_filters"] == [["good"], ["good", "suspect"]]


def test_derived_metrics_list_no_computed_filters_for_an_unanalysed_run(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, _biomass_id, _product_id = _seed_growth_run(
        guarded_database.database_url, dense_points=0
    )
    with TestClient(app) as client:
        listed = client.get(f"/api/runs/{run_id}/derived-metrics")

    assert listed.status_code == 200, listed.text
    assert listed.json()["metrics"] == []
    assert listed.json()["computed_quality_filters"] == []
