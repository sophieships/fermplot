"""PostgreSQL contract coverage for bounded retained-measurement selection."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import MeasurementChannel, MeasurementType, ProcessPhase, Run, Unit
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.channel_decimation import decimate_series
from app.services.channel_series import read_channel_series
from tests.scientific_read_fixtures import FixtureReading, establish_scientific_read_fixture
from tests.value_fidelity_oracle import decode_origins

CONTRACT_FIXTURE = (
    Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/run-data-bounded-selection.json"
)


def _fixture_cases() -> list[dict]:
    return json.loads(CONTRACT_FIXTURE.read_text())["cases"]


def _storable_cases() -> list[dict]:
    """Leave out the cases whose values storage refuses; ``test_downsample.py`` runs them."""
    return [case for case in _fixture_cases() if all(row[2] != "Infinity" for row in case["rows"])]


def _actor(workspace_id: UUID = DEVELOPMENT_SANDBOX_ID) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="bounded-query-test",
        principal_type="service",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(
            id=workspace_id,
            slug="bounded-query-test",
            name="Bounded Query Test",
            role="viewer",
        ),
    )


def _retained(
    db: Session,
    *,
    run_ids,
    max_points: int,
    row_ids: dict[int, UUID] | None = None,
    **selection,
):
    """Read the selection from channel rows and name each retained point by its row."""
    retained = []
    for series in read_channel_series(db, _actor(), run_ids=run_ids, **selection).series:
        points = series.points
        decimated = decimate_series(
            points.time_hours, points.value, max_points, unavailable=points.unavailable
        )
        retained_ids = [
            row_ids[int(points.point(index).observation_origin["row_index"])]
            if row_ids is not None
            else points.point(index).observation_origin["row_index"]
            for index in decimated.indices
        ]
        retained.append((series, decimated, retained_ids))
    return retained


def _fixture_readings(
    *,
    rows: list[list],
    run: Run,
    metric: MeasurementType,
    ts_utc_for=None,
) -> tuple[list[FixtureReading], dict[int, UUID]]:
    ordered = sorted(rows, key=lambda row: (row[1], UUID(row[0])))
    readings: list[FixtureReading] = []
    row_ids: dict[int, UUID] = {}
    for row_index, row in enumerate(ordered):
        measurement_id, time_hours, value, quality = row
        condition = "nan" if value == "NaN" else "blank" if value is None else None
        if value == "NaN":
            value = float("nan")
        elif value == "Infinity":
            value = float("inf")
        row_ids[row_index] = UUID(measurement_id)
        readings.append(
            FixtureReading(
                workspace_id=run.workspace_id,
                run_id=run.id,
                measurement_type_id=metric.id,
                measurement_type_version=1,
                measurement_metadata={"unit_symbol": "AU"},
                time_hours=time_hours,
                ts_utc=ts_utc_for(row) if ts_utc_for is not None else None,
                quality=quality,
                value_numeric=value,
                value_text="missing" if value is None else None,
                value_condition=condition,
                row_index=row_index,
            )
        )
    return readings, row_ids


@pytest.mark.integration
def test_postgresql_selector_matches_every_canonical_fixture_case(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            seeded: list[tuple[dict, Run, MeasurementType, dict[int, UUID]]] = []
            all_readings: list[FixtureReading] = []
            for index, case in enumerate(_storable_cases()):
                metric = MeasurementType(
                    id=uuid4(),
                    code=f"bounded_fixture_{index}",
                    name=case["name"],
                    current_version=1,
                )
                run = Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name=case["name"],
                    status="completed",
                )
                db.add_all([metric, run])
                db.flush()
                readings, row_ids = _fixture_readings(rows=case["rows"], run=run, metric=metric)
                all_readings.extend(readings)
                seeded.append((case, run, metric, row_ids))
            establish_scientific_read_fixture(db, readings=all_readings)
            db.commit()

            for case, run, metric, row_ids in seeded:
                filters = case["filters"]
                [(series, decimated, retained_ids)] = _retained(
                    db,
                    run_ids=[run.id],
                    max_points=case["max_points"],
                    row_ids=row_ids,
                    metric_codes=[metric.code],
                    qualities=filters["quality"],
                    start_hours=filters["start_hours"],
                    end_hours=filters["end_hours"],
                )
                expected = case["expected"]
                assert [str(item) for item in retained_ids] == expected["retained_ids"], case[
                    "name"
                ]
                assert len(retained_ids) == expected["returned_point_count"]
                assert series.plottable_count == expected["original_point_count"]
                assert decimated.original_point_count == expected["original_point_count"]
                assert (series.plottable_count > case["max_points"]) is expected["downsampled"]
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("max_points", [2, 3])
def test_postgresql_selector_keeps_only_endpoints_when_no_interior_bucket_fits(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    max_points: int,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)

    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code=f"bounded_endpoint_cap_{max_points}", name="Cap", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name=f"Endpoint cap {max_points}",
                status="completed",
            )
            endpoint_ids = [
                UUID("00000000-0000-0000-0000-000000000101"),
                UUID("00000000-0000-0000-0000-000000000105"),
            ]
            rows = [
                [str(endpoint_ids[0]), 0.0, 10.0, "good"],
                ["00000000-0000-0000-0000-000000000102", 1.0, -100.0, "good"],
                ["00000000-0000-0000-0000-000000000103", 2.0, 999.0, "good"],
                ["00000000-0000-0000-0000-000000000104", 3.0, -999.0, "good"],
                [str(endpoint_ids[1]), 4.0, 20.0, "good"],
            ]
            db.add_all([metric, run])
            db.flush()
            readings, row_ids = _fixture_readings(rows=rows, run=run, metric=metric)
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()

            [(series, _decimated, retained_ids)] = _retained(
                db,
                run_ids=[run.id],
                row_ids=row_ids,
                metric_codes=[metric.code],
                max_points=max_points,
            )

        assert retained_ids == endpoint_ids
        assert series.plottable_count == 5
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.scale
def test_dense_probe_hydrates_only_bounded_rows_beside_sparse_metric(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    loaded_channels: list[UUID] = []
    listener_attached = False

    def observe_load(target: MeasurementChannel, _context) -> None:
        loaded_channels.append(target.id)

    try:
        with Session(engine) as db:
            seed_development(db)
            dense = MeasurementType(
                id=uuid4(), code="bounded_dense_probe", name="Dense", current_version=1
            )
            sparse = MeasurementType(
                id=uuid4(), code="bounded_sparse_assay", name="Sparse", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Bounded hydration probe",
                status="completed",
            )
            db.add_all([dense, sparse, run])
            db.flush()
            readings = [
                FixtureReading(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=dense.id,
                    measurement_type_version=1,
                    time_hours=index / 3600.0,
                    value_numeric=float(index % 997),
                    quality="good",
                )
                for index in range(50_000)
            ] + [
                FixtureReading(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=sparse.id,
                    measurement_type_version=1,
                    time_hours=float(index),
                    value_numeric=float(index),
                    quality="good",
                )
                for index in range(25)
            ]
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()
            run_id = run.id
            dense_code = dense.code
            sparse_code = sparse.code

        event.listen(MeasurementChannel, "load", observe_load)
        listener_attached = True
        with Session(engine) as db:
            retained = {
                series.identity.variable_name: (series, retained_ids)
                for series, _decimated, retained_ids in _retained(
                    db, run_ids=[run_id], max_points=100
                )
            }

            assert len(retained[dense_code][1]) == 100
            assert len(retained[sparse_code][1]) == 25
            assert retained[dense_code][0].plottable_count == 50_000
            assert retained[sparse_code][0].plottable_count == 25
            assert len(loaded_channels) <= 10
    finally:
        if listener_attached:
            event.remove(MeasurementChannel, "load", observe_load)
        engine.dispose()


@pytest.mark.integration
def test_both_endpoints_use_identical_fixture_ids_from_the_shared_seam(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    case = next(
        case for case in _fixture_cases() if case["name"] == "equal_extrema_choose_earliest"
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="bounded_shared_caller", name="Shared caller", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Shared retained selector",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            readings, _ = _fixture_readings(rows=case["rows"], run=run, metric=metric)
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        detail = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
            params={
                "series_representation": "acquisition-v2",
                "metrics": metric_code,
                "max_points": 10,
            },
        )
        comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v2",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 10,
            },
        )

    assert detail.status_code == comparison.status_code == 200
    rows = {row[0]: row for row in case["rows"]}
    retained = [
        (rows[measurement_id][1], rows[measurement_id][2])
        for measurement_id in case["expected"]["retained_ids"]
    ]
    variable = detail.json()["variables"][0]
    assert list(zip(variable["times"], variable["values"], strict=True)) == retained
    compared = comparison.json()["series"][0]
    assert list(zip(compared["times"], compared["values"], strict=True)) == retained
    assert detail.json()["variables"][0]["original_point_count"] == 12
    assert comparison.json()["series"][0]["original_point_count"] == 12


@pytest.mark.integration
def test_run_data_and_comparison_expose_cadence_and_protected_gap(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    minute = 1.0 / 60.0
    first_segment = [100.0 + index * minute for index in range(25)]
    gap_start = first_segment[-1] + 6.0
    times = first_segment + [gap_start + index * minute for index in range(35)]
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="cadence_gap_probe", name="Cadence gap probe", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Cadence gap fixture",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            establish_scientific_read_fixture(
                db,
                readings=[
                    FixtureReading(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=time_hours,
                        quality="good",
                        value_numeric=1.0,
                    )
                    for time_hours in times
                ],
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        detail = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
            params={
                "series_representation": "acquisition-v2",
                "metrics": metric_code,
                "max_points": 1_000,
            },
        )
        decimated = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
            params={
                "series_representation": "acquisition-v2",
                "metrics": metric_code,
                "max_points": 10,
            },
        )
        comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v2",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 1_000,
            },
        )

    assert detail.status_code == decimated.status_code == comparison.status_code == 200
    variable = detail.json()["variables"][0]
    [[gap_index, reason]] = variable["breaks"]
    assert reason == "cadence"
    assert variable["median_interval_hours"] == pytest.approx(minute)
    assert variable["times"][gap_index] == pytest.approx(first_segment[-1])
    assert variable["times"][gap_index + 1] == pytest.approx(gap_start)

    # Decimated, the hole's own neighbours are dropped, but the retained pair that
    # spans the hole still carries the flag, and the bound still holds.
    bounded = decimated.json()["variables"][0]
    assert len(bounded["times"]) <= 10
    [[bounded_index, reason]] = bounded["breaks"]
    assert reason == "cadence"
    assert bounded["times"][bounded_index] <= first_segment[-1]
    assert bounded["times"][bounded_index + 1] >= gap_start

    compared = comparison.json()["series"][0]
    assert compared["median_interval_hours"] == pytest.approx(variable["median_interval_hours"])
    assert [index for index, flag in enumerate(compared["gap_after"]) if flag] == [gap_index]
    assert compared["times"] == pytest.approx(variable["times"])


@pytest.mark.integration
def test_irregular_continuous_series_has_cadence_without_a_gap(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code="cadence_irregular_continuous",
                name="Irregular continuous",
                current_version=1,
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Irregular continuous fixture",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            establish_scientific_read_fixture(
                db,
                readings=[
                    FixtureReading(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=time_hours,
                        quality="good",
                        value_numeric=float(index),
                    )
                    for index, time_hours in enumerate([5.0, 6.0, 8.0, 11.0, 12.0])
                ],
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
            params={
                "series_representation": "acquisition-v2",
                "metrics": metric_code,
                "max_points": 10,
            },
        )

    assert response.status_code == 200
    variable = response.json()["variables"][0]
    assert variable["median_interval_hours"] == pytest.approx(1.5)
    assert variable["breaks"] == []


@pytest.mark.integration
def test_burst_cadence_series_stays_within_the_point_budget(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A gap-per-burst probe must not widen hydration: gaps are flagged, never retained."""
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    second = 1.0 / 3600.0
    times = [burst + sample * second for burst in range(400) for sample in range(3)]
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code="burst_cadence_probe",
                name="Burst cadence probe",
                current_version=1,
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Burst cadence fixture",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            establish_scientific_read_fixture(
                db,
                readings=[
                    FixtureReading(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=time_hours,
                        quality="good",
                        value_numeric=float(index),
                    )
                    for index, time_hours in enumerate(times)
                ],
            )
            db.commit()
            run_id = run.id

        with Session(engine) as db:
            [(_series, decimated, retained_ids)] = _retained(db, run_ids=[run_id], max_points=40)
    finally:
        engine.dispose()

    assert len(retained_ids) <= 40
    assert decimated.original_point_count == 1_200
    assert decimated.gap_after.any()


@pytest.mark.integration
@pytest.mark.core
def test_comparison_phase_filters_before_selection(development_db, api_client):
    db = development_db
    metric = MeasurementType(
        id=uuid4(), code="bounded_phase_metric", name="Phase metric", current_version=1
    )
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Phase before selection",
        status="completed",
    )
    db.add_all([metric, run])
    db.flush()
    establish_scientific_read_fixture(
        db,
        readings=[
            FixtureReading(
                workspace_id=run.workspace_id,
                run_id=run.id,
                measurement_type_id=metric.id,
                time_hours=float(hour),
                value_numeric=float(hour),
                row_index=100 + hour,
            )
            for hour in range(20)
        ],
    )
    db.add(
        ProcessPhase(
            id=uuid4(),
            run_id=run.id,
            phase_type="production",
            start_time_hours=5.0,
            end_time_hours=14.0,
        )
    )
    run_id = str(run.id)
    db.commit()
    client = api_client()
    request = {
        "series_representation": "acquisition-v2",
        "run_ids": [run_id],
        "max_points_per_series": 10,
        "phase_filter": "growth",
    }
    selected = client.post("/api/runs/compare", json={**request, "phase_filter": "production"})
    assert selected.status_code == 200, selected.text
    assert selected.json()["warnings"] == []
    [series] = selected.json()["series"]
    assert series["times"] == [5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    rows = [item["row_index"] for item in decode_origins(series["observation_origins"])]
    assert rows == [105, 106, 107, 108, 109, 110, 111, 112, 113, 114]
    assert series["original_point_count"] == 10
    assert not series["downsampled"]

    missing = client.post("/api/runs/compare", json=request)
    assert missing.status_code == 200, missing.text
    assert missing.json()["series"] == []
    [warning] = missing.json()["warnings"]
    assert warning["code"] == "missing_phase"
    assert warning["detail"] == {"run_id": run_id, "phase_filter": "growth"}

    strict = client.post("/api/runs/compare", json={**request, "compatibility_mode": "strict"})
    assert strict.status_code == 422, strict.text
    assert strict.json()["detail"]["warnings"][0]["code"] == "missing_phase"


@pytest.mark.integration
def test_event_anchor_selects_by_persisted_order_then_returns_aligned_order(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    case = next(
        case for case in _fixture_cases() if case["name"] == "equal_extrema_choose_earliest"
    )
    engine = create_engine(guarded_database.database_url)
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    values_by_id = {row[0]: row[2] for row in case["rows"]}
    aligned_by_id: dict[str, float] = {}
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="bounded_event_order", name="Event order", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Persisted versus aligned order",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            for row in case["rows"]:
                aligned_by_id[row[0]] = 100.0 - row[1]
            readings, _ = _fixture_readings(
                rows=case["rows"],
                run=run,
                metric=metric,
                ts_utc_for=lambda row: anchor + timedelta(hours=aligned_by_id[row[0]]),
            )
            from app.models.domain import RunEvent

            db.add(
                RunEvent(
                    id=uuid4(),
                    run_id=run.id,
                    event_type="inoculation",
                    event_ts_utc=anchor,
                    time_source="manual",
                )
            )
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v2",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 10,
                "event_anchor_kind": "inoculation",
            },
        )

    assert response.status_code == 200, response.text
    series = response.json()["series"][0]
    retained_ids = case["expected"]["retained_ids"]
    expected_in_aligned_order = sorted(retained_ids, key=aligned_by_id.__getitem__)
    assert series["times"] == [
        aligned_by_id[measurement_id] for measurement_id in expected_in_aligned_order
    ]
    assert series["values"] == [
        values_by_id[measurement_id] for measurement_id in expected_in_aligned_order
    ]


@pytest.mark.integration
def test_omitted_metrics_preserves_discovered_missing_series(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="bounded_discovered", name="Discovered", current_version=1
            )
            runs = [
                Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name=f"Discovered {index}",
                    status="completed",
                )
                for index in range(2)
            ]
            db.add_all([metric, *runs])
            db.flush()
            establish_scientific_read_fixture(
                db,
                readings=[
                    FixtureReading(
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=runs[0].id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=0.0,
                        quality="good",
                        value_numeric=1.0,
                    )
                ],
            )
            db.commit()
            run_ids = [str(run.id) for run in runs]
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={"series_representation": "acquisition-v2", "run_ids": run_ids},
        )

    assert response.status_code == 200, response.text
    assert response.json()["missing_series"] == [
        {
            "run_id": run_ids[1],
            "variable_name": metric_code,
            "reason": "no_numeric_measurements",
            "descriptor": None,
        }
    ]


@pytest.mark.integration
@pytest.mark.core
def test_mixed_unit_populations_are_reduced_and_returned_separately(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code="mixed_unit_series",
                name="Titer",
                current_version=1,
                method="HPLC",
                basis="broth",
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Mixed units",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            run_id = str(run.id)
            readings = []
            for unit, scale in [("g/L", 1), ("mM", 1000), ("1", 10)]:
                unit_id = db.scalars(select(Unit.id).where(Unit.symbol == unit)).one()
                for index in range(30):
                    value = -5 if index == 7 else 80 if index == 14 else index
                    readings.append(
                        FixtureReading(
                            workspace_id=DEVELOPMENT_SANDBOX_ID,
                            run_id=run.id,
                            measurement_type_id=metric.id,
                            measurement_type_version=1,
                            time_hours=index,
                            value_numeric=value * scale,
                            quality="good",
                            unit_id=unit_id,
                        )
                    )
            readings.append(
                FixtureReading(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    time_hours=30,
                    value_text="not measured",
                    unit_id=unit_id,
                )
            )
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()
        with TestClient(app) as client:
            detail = client.get(
                f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
                params={"series_representation": "acquisition-v2", "max_points": 10},
            )
            request = {
                "series_representation": "acquisition-v2",
                "run_ids": [run_id],
                "max_points_per_series": 10,
                "requested_unit": "kg",
            }
            comparison = client.post("/api/runs/compare", json=request)
            strict = client.post(
                "/api/runs/compare", json={**request, "compatibility_mode": "strict"}
            )
        assert strict.status_code == 422, strict.text
        refusal = strict.json()["detail"]
        assert refusal["code"] == "comparison_incompatible"
        assert {warning["code"] for warning in refusal["warnings"]} == {
            "unit_mismatch",
            "unsafe_conversion",
        }
        assert detail.status_code == comparison.status_code == 200
        variables = detail.json()["variables"]
        compared = comparison.json()["series"]
        warnings = {w["code"]: w["detail"] for w in comparison.json()["warnings"]}
        assert warnings["non_numeric_skipped"] == {
            "run_id": run_id,
            "variable_name": "mixed_unit_series",
        }
        assert warnings["unsafe_conversion"] == {
            "variable_name": "mixed_unit_series",
            "requested_unit": "kg",
            "units": ["1", "g/L", "mM"],
        }
        assert warnings["unit_mismatch"]["units"] == ["1", "g/L", "mM"]
        assert len(variables) == len(compared) == 3
        assert len({variable["series_id"] for variable in variables}) == 3
        assert len({series["series_id"] for series in compared}) == 3
        for variable in variables:
            scale = {"g/L": 1, "mM": 1000, "1": 10}[variable["unit"]]
            assert variable["original_point_count"] == 30
            assert len(variable["times"]) <= 10
            assert variable["times"][0] == 0 and variable["times"][-1] == 29
            assert min(variable["values"]) == -5 * scale
            assert max(variable["values"]) == 80 * scale
            assert variable["median_interval_hours"] == 1
            matching = next(series for series in compared if series["unit"] == variable["unit"])
            assert matching["values"] == variable["values"]
        warning = next(
            item for item in detail.json()["warnings"] if item["code"] == "unit_mismatch"
        )
        assert warning["count"] == 90
        assert warning["detail"] == [{"metric": "mixed_unit_series", "units": ["1", "g/L", "mM"]}]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_independent_probes_keep_native_series_and_withhold_pooled_summary(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="independent_probe", name="Independent Probe", current_version=1
            )
            run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Two probes")
            db.add_all([metric, run])
            db.flush()
            for values in ([1.0, 2.0], [10.0, 20.0]):
                establish_scientific_read_fixture(
                    db,
                    readings=[
                        FixtureReading(
                            workspace_id=run.workspace_id,
                            run_id=run.id,
                            measurement_type_id=metric.id,
                            measurement_type_version=1,
                            time_hours=index,
                            value_numeric=value,
                            quality="good",
                        )
                        for index, value in enumerate(values)
                    ],
                    new_acquisition=True,
                )
            db.commit()
            run_id = str(run.id)
        with TestClient(app) as client:
            detail = client.get(
                f"/api/runs/{run_id}/data", params={"series_representation": "acquisition-v2"}
            )
            comparison = client.post(
                "/api/runs/compare",
                json={"series_representation": "acquisition-v2", "run_ids": [run_id]},
            )
            summary = client.get(
                "/api/runs/summary",
                params={
                    "ids": run_id,
                    "columns": "metric:independent_probe:mean",
                    "sparkline": "independent_probe",
                },
            )
        assert detail.status_code == comparison.status_code == summary.status_code == 200
        variables = detail.json()["variables"]
        assert sorted(variable["values"] for variable in variables) == [[1, 2], [10, 20]]
        assert len({variable["acquisition_id"] for variable in variables}) == 2
        assert len({variable["series_id"] for variable in variables}) == 2
        assert all(
            variable["original_point_count"]
            == len(variable["observation_origins"]["row_steps"])
            == 2
            for variable in variables
        )
        assert len(comparison.json()["series"]) == 2
        entry = summary.json()["runs"][0]
        assert entry["metrics"][0]["value"] is None
        assert entry["metrics"][0]["series_count"] == 2
        assert entry["metrics"][0]["unavailable_reason"] == "multiple_series"
        assert entry["sparkline"] is None
        assert entry["sparkline_series_count"] == 2
    finally:
        engine.dispose()
