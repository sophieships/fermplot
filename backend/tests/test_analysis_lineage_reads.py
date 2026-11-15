"""PostgreSQL coverage for the analysis read paths that scale with a run's measurements."""

from __future__ import annotations

import math
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import AnalysisRun, Measurement, MeasurementType, Run
from app.services import derived_metrics
from app.core.digests import canonical_sequence_digest
from app.services.derived_metrics import DerivedMetricService
from app.services.scientific_eligibility import REVIEW_KEY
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
                        analysis_role="peak",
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
            peak = MeasurementType(
                id=uuid4(),
                code="bounded_analysis_peak",
                name="Bounded peak",
                current_version=1,
                analysis_role="peak",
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
            db.add_all([biomass, peak, dense, run])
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
                    for metric, scale in ((biomass, 0.1), (peak, 0.5))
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
            return run.id, biomass.id, peak.id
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
    run_id, _biomass_id, _peak_id = _seed_growth_run(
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
    run_id, biomass_id, peak_id = _seed_growth_run(guarded_database.database_url, dense_points=0)
    with TestClient(app) as client:
        recomputed = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
        assert recomputed.status_code == 200, recomputed.text
        assert not any(metric["stale"] for metric in _derived_metrics(client, run_id))

        engine = create_engine(guarded_database.database_url)
        try:
            with Session(engine) as db:
                db.get(MeasurementType, biomass_id).analysis_role = "peak"
                db.get(MeasurementType, peak_id).analysis_role = "biomass"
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
    run_id, _biomass_id, _peak_id = _seed_growth_run(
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
    run_id, _biomass_id, _peak_id = _seed_growth_run(
        guarded_database.database_url, dense_points=0
    )
    with TestClient(app) as client:
        listed = client.get(f"/api/runs/{run_id}/derived-metrics")

    assert listed.status_code == 200, listed.text
    assert listed.json()["metrics"] == []
    assert listed.json()["computed_quality_filters"] == []


def _shape(role: str, hour: int) -> float:
    if role == "peak":
        return 2.0 if hour % 6 == 3 else 1.0
    return math.exp(0.2 * hour)


def _seed_series(database_url: str, series) -> tuple[UUID, list[UUID]]:
    """Seed one run with one acquisition per ``(name, role, quality)`` entry."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Lineage staleness run",
                status="completed",
            )
            metrics: dict[str, MeasurementType] = {}
            for name, role, _quality in series:
                if name not in metrics:
                    metrics[name] = MeasurementType(
                        id=uuid4(),
                        code=f"lineage_{uuid4().hex[:8]}",
                        name=name,
                        current_version=1,
                        analysis_role=role,
                    )
            db.add_all([run, *metrics.values()])
            db.flush()
            for offset, (name, role, quality) in enumerate(series):
                db.execute(
                    insert(Measurement),
                    [
                        {
                            "id": uuid4(),
                            "workspace_id": DEVELOPMENT_SANDBOX_ID,
                            "run_id": run.id,
                            "measurement_type_id": metrics[name].id,
                            "measurement_type_version": 1,
                            "quality": quality,
                            "time_hours": float(hour),
                            "value_numeric": (offset + 1) * _shape(role, hour),
                        }
                        for hour in range(SPARSE_POINTS)
                    ],
                )
                establish_scientific_read_fixture(db, run_ids=[run.id], new_acquisition=True)
            db.commit()
            return run.id, [metric.id for metric in metrics.values()]
    finally:
        engine.dispose()


def _stale_after(database_url: str, run_id: UUID, change) -> list[bool]:
    """Recompute the run, apply ``change`` to the database and read each metric's staleness."""
    with TestClient(app) as client:
        recomputed = client.post(f"/api/runs/{run_id}/derived-metrics/recompute", json={})
        assert recomputed.status_code == 200, recomputed.text
        assert not any(metric["stale"] for metric in _derived_metrics(client, run_id))
        engine = create_engine(database_url)
        try:
            with Session(engine) as db:
                change(db)
                db.commit()
        finally:
            engine.dispose()
        metrics = _derived_metrics(client, run_id)
    assert metrics
    return [metric["stale"] for metric in metrics]


def test_derived_metrics_read_stale_when_unit_evidence_makes_a_series_ineligible(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, (_biomass_id, peak_id) = _seed_series(
        guarded_database.database_url,
        [("Biomass", "biomass", "good"), ("Peak", "peak", "good")],
    )

    def change_the_peak_catalogue_entry(db: Session) -> None:
        db.get(MeasurementType, peak_id).molar_mass = 180.16

    stale = _stale_after(guarded_database.database_url, run_id, change_the_peak_catalogue_entry)

    assert all(stale)


def test_derived_metrics_read_stale_when_a_rename_changes_which_metric_fills_a_role(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, (first_id, _second_id) = _seed_series(
        guarded_database.database_url,
        [("Biomass A", "biomass", "good"), ("Biomass B", "biomass", "good")],
    )

    def rename_the_selected_metric(db: Session) -> None:
        db.get(MeasurementType, first_id).name = "Biomass C"

    stale = _stale_after(guarded_database.database_url, run_id, rename_the_selected_metric)

    assert all(stale)


def test_derived_metrics_read_stale_when_a_row_outside_the_quality_filter_is_withheld(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, (biomass_id, _peak_id) = _seed_series(
        guarded_database.database_url,
        [
            ("Biomass", "biomass", "good"),
            ("Biomass", "biomass", "bad"),
            ("Peak", "peak", "good"),
        ],
    )

    def withhold_the_bad_biomass_series(db: Session) -> None:
        rows = db.scalars(
            select(Measurement).where(
                Measurement.run_id == run_id,
                Measurement.measurement_type_id == biomass_id,
                Measurement.quality == "bad",
            )
        ).all()
        for row in rows:
            row.measurement_metadata = {
                **(row.measurement_metadata or {}),
                REVIEW_KEY: {
                    "schema_version": 1,
                    "decision": "withheld",
                    "metric_id": str(row.measurement_type_id),
                    "normalized_id": str(row.normalized_measurement_id),
                    "unit_id": str(row.unit_id),
                    "metric_version": row.measurement_type_version,
                },
            }

    stale = _stale_after(guarded_database.database_url, run_id, withhold_the_bad_biomass_series)

    assert all(stale)


def test_derived_metrics_stay_current_when_a_column_analysis_does_not_read_changes(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, _metric_ids = _seed_series(
        guarded_database.database_url,
        [("Biomass", "biomass", "good"), ("Peak", "peak", "good")],
    )

    def annotate_every_row(db: Session) -> None:
        for row in db.scalars(select(Measurement).where(Measurement.run_id == run_id)):
            row.measurement_metadata = {**(row.measurement_metadata or {}), "note": "checked"}

    stale = _stale_after(guarded_database.database_url, run_id, annotate_every_row)

    assert not any(stale)
