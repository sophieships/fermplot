"""PostgreSQL contract coverage for bounded retained-measurement selection."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

from tests.scientific_read_fixtures import establish_scientific_read_fixture
from app.services.scientific_catalog import scientific_catalog_fingerprint

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert, literal, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, ProcessPhase, Run
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.retained_measurements import retained_cte, select_retained_measurements


CONTRACT_FIXTURE = (
    Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/run-data-bounded-selection.json"
)


def _fixture_cases() -> list[dict]:
    return json.loads(CONTRACT_FIXTURE.read_text())["cases"]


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


def _compiled_retained_sql(*, with_cadence: bool) -> str:
    from app.services.retained_measurements import measurement_series_statement

    filtered = measurement_series_statement([], catalog_fingerprint="a" * 64).cte(
        "filtered_measurements"
    )
    statement = select(retained_cte(filtered, 40, with_cadence=with_cadence))
    return str(statement.compile(dialect=postgresql.dialect()))


def test_sparkline_selection_does_not_pay_for_cadence():
    """The summary page runs one statement across a page of runs and publishes no gaps."""
    assert "percentile_cont" not in _compiled_retained_sql(with_cadence=False)
    assert "gap_after" not in _compiled_retained_sql(with_cadence=False)
    assert "percentile_cont" in _compiled_retained_sql(with_cadence=True)


def _measurement(
    *,
    row: list,
    run: Run,
    metric: MeasurementType | None,
    metadata_code: str | None = None,
    ts_utc: datetime | None = None,
) -> Measurement:
    measurement_id, time_hours, value, quality = row
    if value == "NaN":
        value = float("nan")
    elif value == "Infinity":
        value = float("inf")
    return Measurement(
        id=UUID(measurement_id),
        workspace_id=run.workspace_id,
        run_id=run.id,
        measurement_type_id=metric.id if metric is not None else None,
        measurement_type_version=1 if metric is not None else None,
        measurement_metadata=(
            {
                "variable_name": metadata_code,
                "variable_display_name": f"Display {metadata_code}",
                "unit_symbol": "AU",
            }
            if metadata_code is not None
            else {"unit_symbol": "AU"}
        ),
        time_hours=time_hours,
        ts_utc=ts_utc,
        quality=quality,
        value_numeric=value,
        value_text="missing" if value is None else None,
    )


@pytest.mark.integration
def test_postgresql_selector_matches_every_canonical_fixture_case(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            if any(row[2] == "Infinity" for case in _fixture_cases() for row in case["rows"]):
                # The fixture probes selector algebra outside the constrained storage domain.
                db.execute(
                    text(
                        "ALTER TABLE measurements DROP CONSTRAINT "
                        "chk_measurements_value_numeric_not_infinite"
                    )
                )
            seeded: list[tuple[dict, Run, MeasurementType]] = []
            for index, case in enumerate(_fixture_cases()):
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
                db.add_all(_measurement(row=row, run=run, metric=metric) for row in case["rows"])
                seeded.append((case, run, metric))
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()

            for case, run, metric in seeded:
                filters = case["filters"]
                result = select_retained_measurements(
                    db,
                    _actor(),
                    catalog_fingerprint=scientific_catalog_fingerprint(db),
                    run_ids=[run.id],
                    max_points=case["max_points"],
                    metric_codes=[metric.code],
                    qualities=filters["quality"],
                    start_hours=filters["start_hours"],
                    end_hours=filters["end_hours"],
                )
                expected = case["expected"]
                assert [str(row.measurement_id) for row in result.rows] == expected[
                    "retained_ids"
                ], case["name"]
                assert result.hydrated_measurement_count == expected["returned_point_count"]
                assert len(result.series_metadata) == 1
                assert result.series_metadata[0].plottable_count == expected["original_point_count"]
                assert (result.series_metadata[0].plottable_count > case["max_points"]) is expected[
                    "downsampled"
                ]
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
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    statements: list[str] = []

    def observe_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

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
            db.add_all(_measurement(row=row, run=run, metric=metric) for row in rows)
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()

            event.listen(engine, "before_cursor_execute", observe_sql)
            try:
                result = select_retained_measurements(
                    db,
                    _actor(),
                    catalog_fingerprint=scientific_catalog_fingerprint(db),
                    run_ids=[run.id],
                    metric_codes=[metric.code],
                    max_points=max_points,
                )
            finally:
                event.remove(engine, "before_cursor_execute", observe_sql)

        assert [row.measurement_id for row in result.rows] == endpoint_ids
        assert result.series_metadata[0].plottable_count == 5
        assert result.hydrated_measurement_count == 2
        assert result.hydrated_measurement_count <= max_points
        retained_sql = next(sql for sql in statements if "plot_measurements AS" in sql)
        assert "bucketed_plot_measurements" not in retained_sql
        assert "ranked_plot_measurements" not in retained_sql
    finally:
        engine.dispose()


def test_selector_rejects_max_points_below_two_before_query():
    db = Mock(spec=Session)

    with pytest.raises(ValueError, match="max_points must be at least 2"):
        select_retained_measurements(
            db, _actor(), run_ids=[], max_points=1, catalog_fingerprint="a" * 64
        )

    db.execute.assert_not_called()


@pytest.mark.integration
def test_dense_probe_hydrates_only_bounded_rows_beside_sparse_metric(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    loaded_measurements: list[UUID] = []
    listener_attached = False

    def observe_load(target: Measurement, _context) -> None:
        loaded_measurements.append(target.id)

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
                        "measurement_type_id": dense.id,
                        "time_hours": index / 3600.0,
                        "value_numeric": float(index % 997),
                    }
                    for index in range(50_000)
                ]
                + [
                    {
                        **common,
                        "id": uuid4(),
                        "measurement_type_id": sparse.id,
                        "time_hours": float(index),
                        "value_numeric": float(index),
                    }
                    for index in range(25)
                ],
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = run.id
            dense_code = dense.code
            sparse_code = sparse.code

        event.listen(Measurement, "load", observe_load)
        listener_attached = True
        with Session(engine) as db:
            result = select_retained_measurements(
                db,
                _actor(),
                catalog_fingerprint=scientific_catalog_fingerprint(db),
                run_ids=[run_id],
                max_points=100,
            )
            by_metric: dict[str, list] = {}
            for row in result.rows:
                by_metric.setdefault(row.variable_name, []).append(row)
            metadata = {item.variable_name: item for item in result.series_metadata}

            assert len(by_metric[dense_code]) == 100
            assert len(by_metric[sparse_code]) == 25
            assert metadata[dense_code].plottable_count == 50_000
            assert metadata[sparse_code].plottable_count == 25
            assert result.hydrated_measurement_count == 125
            assert loaded_measurements == []
            hydrated = [obj for obj in db.identity_map.values() if isinstance(obj, Measurement)]
            assert hydrated == []
    finally:
        if listener_attached:
            event.remove(Measurement, "load", observe_load)
        engine.dispose()


@pytest.mark.integration
def test_both_endpoints_use_identical_fixture_ids_from_the_shared_seam(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.add_all(_measurement(row=row, run=run, metric=metric) for row in case["rows"])
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    from app.api.endpoints import runs as runs_endpoint

    observed_ids: list[list[str]] = []
    production_selector = runs_endpoint.select_retained_measurements

    def observe_selector(*args, **kwargs):
        result = production_selector(*args, **kwargs)
        observed_ids.append([str(row.measurement_id) for row in result.rows])
        return result

    monkeypatch.setattr(runs_endpoint, "select_retained_measurements", observe_selector)
    with TestClient(app) as client:
        detail = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
            params={
                "series_representation": "acquisition-v1",
                "metrics": metric_code,
                "max_points": 10,
            },
        )
        comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 10,
            },
        )

    assert detail.status_code == comparison.status_code == 200
    assert observed_ids == [case["expected"]["retained_ids"]] * 2
    assert detail.json()["variables"][0]["original_point_count"] == 12
    assert comparison.json()["series"][0]["original_point_count"] == 12


@pytest.mark.integration
def test_run_data_and_comparison_expose_cadence_and_protected_gap(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality="good",
                    value_numeric=1.0,
                )
                for time_hours in times
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        detail = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
            params={
                "series_representation": "acquisition-v1",
                "metrics": metric_code,
                "max_points": 1_000,
            },
        )
        decimated = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
            params={
                "series_representation": "acquisition-v1",
                "metrics": metric_code,
                "max_points": 10,
            },
        )
        comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 1_000,
            },
        )

    assert detail.status_code == decimated.status_code == comparison.status_code == 200
    variable = detail.json()["variables"][0]
    gap_index = variable["gap_after"].index(True)
    assert variable["median_interval_hours"] == pytest.approx(minute)
    assert variable["times"][gap_index] == pytest.approx(first_segment[-1])
    assert variable["times"][gap_index + 1] == pytest.approx(gap_start)
    assert sum(variable["gap_after"]) == 1

    # Decimated, the hole's own neighbours are dropped, but the retained pair that
    # spans the hole still carries the flag, and the bound still holds.
    bounded = decimated.json()["variables"][0]
    assert len(bounded["times"]) <= 10
    assert sum(bounded["gap_after"]) == 1
    bounded_index = bounded["gap_after"].index(True)
    assert bounded["times"][bounded_index] <= first_segment[-1]
    assert bounded["times"][bounded_index + 1] >= gap_start

    compared = comparison.json()["series"][0]
    assert compared["median_interval_hours"] == pytest.approx(variable["median_interval_hours"])
    assert compared["gap_after"] == variable["gap_after"]
    assert [point["time_hours"] for point in compared["points"]] == pytest.approx(variable["times"])


@pytest.mark.integration
def test_irregular_continuous_series_has_cadence_without_a_gap(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality="good",
                    value_numeric=float(index),
                )
                for index, time_hours in enumerate([5.0, 6.0, 8.0, 11.0, 12.0])
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.get(
            f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
            params={
                "series_representation": "acquisition-v1",
                "metrics": metric_code,
                "max_points": 10,
            },
        )

    assert response.status_code == 200
    variable = response.json()["variables"][0]
    assert variable["median_interval_hours"] == pytest.approx(1.5)
    assert variable["gap_after"] == [False, False, False, False, False]


@pytest.mark.integration
def test_burst_cadence_series_stays_within_the_point_budget(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A gap-per-burst probe must not widen hydration: gaps are flagged, never retained."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality="good",
                    value_numeric=float(index),
                )
                for index, time_hours in enumerate(times)
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = run.id

        with Session(engine) as db:
            result = select_retained_measurements(
                db,
                _actor(),
                catalog_fingerprint=scientific_catalog_fingerprint(db),
                run_ids=[run_id],
                max_points=40,
            )
    finally:
        engine.dispose()

    assert len(result.rows) <= 40
    assert result.rows[0].original_point_count == 1_200
    assert any(row.gap_after for row in result.rows)


@pytest.mark.integration
def test_comparison_phase_filters_before_selection_and_sql_exposes_the_predicate(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    statements: list[str] = []
    listener_attached = False

    def observe_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    try:
        with Session(engine) as db:
            seed_development(db)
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
            ids = [uuid4() for _ in range(20)]
            db.add_all(
                Measurement(
                    id=measurement_id,
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=float(index),
                    quality="good",
                    value_numeric=float(index),
                )
                for index, measurement_id in enumerate(ids)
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
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()

            event.listen(engine, "before_cursor_execute", observe_sql)
            listener_attached = True
            result = select_retained_measurements(
                db,
                _actor(),
                catalog_fingerprint=scientific_catalog_fingerprint(db),
                run_ids=[run.id],
                metric_codes=[metric.code],
                max_points=10,
                phase_type="production",
            )

        assert [row.measurement_id for row in result.rows] == ids[5:15]
        assert result.series_metadata[0].plottable_count == 10
        retained_sql = next(sql for sql in statements if "plot_measurements AS" in sql)
        plot_domain = retained_sql.split("ordered_plot_measurements AS", maxsplit=1)[0]
        assert "measurements.workspace_id" in plot_domain
        assert "measurements.run_id IN" in plot_domain
        assert "process_phases.phase_type" in plot_domain
        assert "EXISTS (SELECT" in plot_domain
        assert "measurements.value_numeric" in plot_domain
    finally:
        if listener_attached:
            event.remove(engine, "before_cursor_execute", observe_sql)
        engine.dispose()


@pytest.mark.integration
def test_event_anchor_selects_by_persisted_order_then_returns_aligned_order(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
                aligned_hour = 100.0 - row[1]
                aligned_by_id[row[0]] = aligned_hour
                db.add(
                    _measurement(
                        row=row,
                        run=run,
                        metric=metric,
                        ts_utc=anchor + timedelta(hours=aligned_hour),
                    )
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
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_id = str(run.id)
            metric_code = metric.code
    finally:
        engine.dispose()

    from app.api.endpoints import runs as runs_endpoint

    observed_ids: list[str] = []
    production_selector = runs_endpoint.select_retained_measurements

    def observe_selector(*args, **kwargs):
        result = production_selector(*args, **kwargs)
        observed_ids.extend(str(row.measurement_id) for row in result.rows)
        return result

    monkeypatch.setattr(runs_endpoint, "select_retained_measurements", observe_selector)
    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [run_id],
                "metrics": [metric_code],
                "max_points_per_series": 10,
                "event_anchor": "inoculation",
            },
        )

    assert response.status_code == 200, response.text
    points = response.json()["series"][0]["points"]
    retained_ids = case["expected"]["retained_ids"]
    assert observed_ids == retained_ids
    expected_in_aligned_order = sorted(retained_ids, key=aligned_by_id.__getitem__)
    assert [point["time_hours"] for point in points] == [
        aligned_by_id[measurement_id] for measurement_id in expected_in_aligned_order
    ]
    assert [point["value"] for point in points] == [
        values_by_id[measurement_id] for measurement_id in expected_in_aligned_order
    ]


@pytest.mark.integration
def test_omitted_metrics_preserves_discovered_missing_series(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=runs[0].id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=0.0,
                    quality="good",
                    value_numeric=1.0,
                )
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            run_ids = [str(run.id) for run in runs]
            metric_code = metric.code
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={"series_representation": "acquisition-v1", "run_ids": run_ids},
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
def test_legacy_metadata_only_metric_is_selected_by_the_shared_query(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            db.execute(
                text("ALTER TABLE measurements ALTER COLUMN measurement_type_id DROP NOT NULL")
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Legacy retained identity",
                status="completed",
            )
            db.add(run)
            db.flush()
            measurement_id = uuid4()
            db.add(
                Measurement(
                    id=measurement_id,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=None,
                    measurement_type_version=None,
                    measurement_metadata={
                        "variable_name": "bounded_legacy_metric",
                        "variable_display_name": "Bounded Legacy Metric",
                        "unit_symbol": "AU",
                    },
                    time_hours=0.0,
                    quality="good",
                    value_numeric=7.0,
                )
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()

            result = select_retained_measurements(
                db,
                _actor(),
                catalog_fingerprint=scientific_catalog_fingerprint(db),
                run_ids=[run.id],
                metric_codes=["bounded_legacy_metric"],
                max_points=10,
            )
    finally:
        engine.dispose()

    assert result.rows == ()
    assert result.eligibility_exclusions[0]["ineligibility_reason"] == "acquisition_unresolved"
    assert result.eligibility_exclusions[0]["count"] == 1
    assert result.eligibility_exclusions[0]["variable_name"] == "bounded_legacy_metric"
    assert result.series_metadata[0].legacy_identity_count == 1
    assert result.series_metadata[0].plottable_count == 0


@pytest.mark.integration
def test_mixed_unit_populations_are_reduced_and_returned_separately(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="mixed_unit_series", name="Titer", current_version=1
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
            for unit, scale in [("g/L", 1), ("mg/L", 1000), (None, 10)]:
                for index in range(30):
                    value = -5 if index == 7 else 80 if index == 14 else index
                    db.add(
                        Measurement(
                            id=uuid4(),
                            workspace_id=DEVELOPMENT_SANDBOX_ID,
                            run_id=run.id,
                            measurement_type_id=metric.id,
                            measurement_type_version=1,
                            time_hours=index,
                            value_numeric=value * scale,
                            quality="good",
                            measurement_metadata={"unit_symbol": unit},
                        )
                    )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
        with TestClient(app) as client:
            detail = client.get(
                f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
                params={"series_representation": "acquisition-v1", "max_points": 10},
            )
            comparison = client.post(
                "/api/runs/compare",
                json={
                    "series_representation": "acquisition-v1",
                    "run_ids": [run_id],
                    "max_points_per_series": 10,
                    "compatibility_mode": "warn",
                },
            )
        assert detail.status_code == comparison.status_code == 200
        variables = detail.json()["variables"]
        compared = comparison.json()["series"]
        assert len(variables) == len(compared) == 3
        assert len({variable["series_id"] for variable in variables}) == 3
        assert len({series["series_id"] for series in compared}) == 3
        for variable in variables:
            scale = {"g/L": 1, "mg/L": 1000, None: 10}[variable["unit"]]
            assert variable["original_point_count"] == 30
            assert len(variable["times"]) <= 10
            assert variable["times"][0] == 0 and variable["times"][-1] == 29
            assert min(variable["values"]) == -5 * scale
            assert max(variable["values"]) == 80 * scale
            assert variable["median_interval_hours"] == 1
            matching = next(series for series in compared if series["unit"] == variable["unit"])
            assert [point["value"] for point in matching["points"]] == variable["values"]
        warning = next(
            item for item in detail.json()["warnings"] if item["code"] == "unit_mismatch"
        )
        assert warning["count"] == 90
        assert warning["detail"] == [
            {"metric": "mixed_unit_series", "units": [None, "g/L", "mg/L"]}
        ]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_independent_probes_keep_native_series_and_withhold_pooled_summary(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
                db.add_all(
                    Measurement(
                        id=uuid4(),
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=index,
                        value_numeric=value,
                        quality="good",
                    )
                    for index, value in enumerate(values)
                )
                establish_scientific_read_fixture(db, run_ids=[run.id], new_acquisition=True)
            db.commit()
            run_id = str(run.id)
        with TestClient(app) as client:
            detail = client.get(
                f"/api/runs/{run_id}/data", params={"series_representation": "acquisition-v1"}
            )
            comparison = client.post(
                "/api/runs/compare",
                json={"series_representation": "acquisition-v1", "run_ids": [run_id]},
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
            variable["original_point_count"] == len(variable["observation_origins"]) == 2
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
