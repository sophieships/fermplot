"""Coverage for the run summary route: parsing, cost bounds and workspace scoping."""

from __future__ import annotations

import random
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UploadedFile,
)
from app.schemas.run_summaries import SPARKLINE_MAX_POINTS
from app.services import run_summaries
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries
from tests.database_synchronization import _count_statements
from tests.downsample_reference import downsample_series
from tests.scientific_read_fixtures import establish_scientific_read_fixture, unavailable_condition
from tests.test_curation_reprocess import _point, _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE, Curation
from tests.unit_resolution_support import adopt_default_units, ingest_session, prepare_catalog

# Points per seeded run for the headline metric; past SPARKLINE_MAX_POINTS so decimation runs.
SERIES_POINTS = 240


def _seed_summary_rows(database_url: str) -> dict[str, str]:
    """One visible run, one hidden run, one empty run, and one run with half-united rows."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)

            gram_per_litre = db.scalar(select(Unit).where(Unit.symbol == "g/L"))
            if gram_per_litre is None:
                gram_per_litre = Unit(
                    id=uuid4(),
                    symbol="g/L",
                    name="Grams per litre",
                    unit_type="concentration",
                )
                db.add(gram_per_litre)
                db.flush()
            titer = MeasurementType(
                id=uuid4(),
                code="summary_titer",
                name="Summary Titer",
                default_unit_id=gram_per_litre.id,
                current_version=1,
            )
            vcd = MeasurementType(
                id=uuid4(),
                code="summary_vcd",
                name="Summary VCD",
                current_version=1,
            )
            half = MeasurementType(
                id=uuid4(),
                code="summary_half",
                name="Summary Half United",
                current_version=1,
            )
            visible = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Summary Visible Run",
                status="completed",
            )
            hidden = Run(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                name="Summary Hidden Run",
                status="completed",
            )
            empty = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Summary Empty Run",
                status="draft",
            )
            half_united = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Summary Half United Run",
                status="completed",
            )
            uploaded = UploadedFile(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                filename="summary.csv",
                file_size=0,
                status="completed",
            )
            db.add_all([titer, vcd, half, visible, hidden, empty, half_united, uploaded])
            db.flush()

            source = DataSource(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=empty.id,
                uploaded_file_id=uploaded.id,
                source_type="csv_upload",
                source_name="summary.csv",
            )
            db.add(source)
            db.flush()
            db.add_all(
                MetricMapping(
                    id=uuid4(),
                    data_source_id=source.id,
                    column_name=f"Column {index}",
                    measurement_type_id=titer.id,
                    resolution_method="fuzzy",
                    confidence=0.4,
                    is_confirmed=False,
                )
                for index in range(2)
            )

            for run, workspace_id, file_id in (
                (visible, DEVELOPMENT_SANDBOX_ID, uploaded.id),
                (hidden, COMPANY_HISTORY_ID, None),
            ):
                for index in range(SERIES_POINTS):
                    quality = "good"
                    if index == 3:
                        quality = "suspect"
                    elif index == 7:
                        quality = "bad"
                    db.add(
                        Measurement(
                            id=uuid4(),
                            workspace_id=workspace_id,
                            file_id=file_id,
                            run_id=run.id,
                            measurement_type_id=vcd.id,
                            measurement_type_version=1,
                            time_hours=float(index),
                            quality=quality,
                            value_numeric=float(index),
                        )
                    )
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        file_id=file_id,
                        run_id=run.id,
                        measurement_type_id=titer.id,
                        measurement_type_version=1,
                        unit_id=gram_per_litre.id,
                        time_hours=SERIES_POINTS - 1.0,
                        quality="good",
                        value_numeric=14.82,
                    )
                )
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        file_id=file_id,
                        run_id=run.id,
                        measurement_type_id=titer.id,
                        measurement_type_version=1,
                        unit_id=gram_per_litre.id,
                        time_hours=0.0,
                        quality="good",
                        value_numeric=1.0,
                    )
                )
            # One row under a unit and one under none, on one metric of one run. SQL
            # aggregates skip NULLs, so min == max would call this agreement.
            for unit_id in (gram_per_litre.id, None):
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        file_id=uploaded.id,
                        run_id=half_united.id,
                        measurement_type_id=half.id,
                        measurement_type_version=1,
                        unit_id=unit_id,
                        time_hours=0.0 if unit_id is None else 1.0,
                        quality="good",
                        value_numeric=2.5,
                    )
                )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            return {
                "visible": str(visible.id),
                "hidden": str(hidden.id),
                "empty": str(empty.id),
                "half_united": str(half_united.id),
            }
    finally:
        engine.dispose()


def _seed_sparkline_rows(
    database_url: str,
    values: list[float],
    *,
    text_rows: int = 0,
    nan_rows: int = 0,
) -> tuple[str, str]:
    """Seed one run whose headline series has caller-provided numeric values."""
    engine = create_engine(database_url)
    code = "summary_decimation"
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code=code,
                name="Summary Decimation",
                current_version=1,
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Summary Decimation Run",
                status="completed",
            )
            db.add_all([metric, run])
            db.flush()
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=index * 0.5,
                    quality="good",
                    value_numeric=value,
                )
                for index, value in enumerate(values)
            )
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=(len(values) + index) * 0.5,
                    quality="good",
                    value_text=f"text-{index}",
                    value_condition="invalid_lexical",
                )
                for index in range(text_rows)
            )
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=(len(values) + text_rows + index) * 0.5,
                    quality="good",
                    value_numeric=float("nan"),
                    value_condition="nan",
                )
                for index in range(nan_rows)
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            return str(run.id), code
    finally:
        engine.dispose()


def _seed_nan_headline_rows(database_url: str) -> tuple[str, str, str]:
    """Seed a NaN-only candidate followed by one with usable numeric rows."""
    engine = create_engine(database_url)
    nan_code = "summary_nan_only"
    real_code = "summary_real_candidate"
    try:
        with Session(engine) as db:
            seed_development(db)
            nan_metric = MeasurementType(
                id=uuid4(), code=nan_code, name="NaN Only", current_version=1
            )
            real_metric = MeasurementType(
                id=uuid4(), code=real_code, name="Real Candidate", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Summary NaN Candidate Run",
                status="completed",
            )
            db.add_all([nan_metric, real_metric, run])
            db.flush()
            for metric, values in (
                (nan_metric, [float("nan")] * 3),
                (real_metric, [2.0, 4.0, 8.0]),
            ):
                db.add_all(
                    Measurement(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        time_hours=index * 0.5,
                        quality="good",
                        value_numeric=value,
                        value_condition=unavailable_condition(value),
                    )
                    for index, value in enumerate(values)
                )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            return str(run.id), nan_code, real_code
    finally:
        engine.dispose()


def _read_statements(statements: list[str]) -> list[str]:
    """Keep SELECT statements, including those introduced by a CTE."""
    return [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith(("SELECT", "WITH"))
    ]


@pytest.mark.integration
def test_run_summary_reports_quality_trend_and_metric_columns(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["visible"]),
                ("ids", ids["empty"]),
                ("columns", "metric:summary_titer:last"),
                ("columns", "metric:summary_vcd:max"),
                ("sparkline", "summary_missing,summary_vcd"),
            ],
        )
        assert response.status_code == 200, response.text
        payload = response.json()

        assert payload["sparkline_metric"]["code"] == "summary_vcd"
        assert payload["columns"] == [
            {
                "code": "summary_titer",
                "name": "Summary Titer",
                "aggregation": "last",
                "unit": "g/L",
            },
            {"code": "summary_vcd", "name": "Summary VCD", "aggregation": "max", "unit": "1"},
        ]

        by_run = {entry["run_id"]: entry for entry in payload["runs"]}
        assert set(by_run) == {ids["visible"], ids["empty"]}

        visible = by_run[ids["visible"]]
        assert visible["quality"] == {
            "good": SERIES_POINTS - 2 + 2,
            "suspect": 1,
            "bad": 1,
        }
        assert visible["metrics"][0]["value"] == pytest.approx(14.82)
        assert visible["metrics"][0]["unit"] == "g/L"
        assert visible["metrics"][1]["value"] == pytest.approx(SERIES_POINTS - 1)
        sparkline = visible["sparkline"]
        assert sparkline["original_point_count"] == SERIES_POINTS - 1
        assert len(sparkline["times"]) <= SPARKLINE_MAX_POINTS
        assert sparkline["values"][0] == pytest.approx(0.0)
        assert sparkline["values"][-1] == pytest.approx(SERIES_POINTS - 1)

        empty = by_run[ids["empty"]]
        assert empty["quality"] == {"good": 0, "suspect": 0, "bad": 0}
        assert empty["mappings_to_review"] == 2
        assert empty["sparkline"] is None
        assert [metric["value"] for metric in empty["metrics"]] == [None, None]


@pytest.mark.integration
@pytest.mark.parametrize("n", [41, 57, 100, 240])
def test_summary_sparkline_matches_the_python_decimator(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    n: int,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    rng = random.Random(n)
    values = [rng.uniform(0, 100) for _ in range(n)]
    values[n // 3] = 1000.0
    values[2 * n // 3] = -5.0
    times = [index * 0.5 for index in range(n)]
    expected_times, expected_values, expected_count = downsample_series(
        times, values, SPARKLINE_MAX_POINTS
    )
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", run_id), ("sparkline", code)],
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == expected_times
    assert sparkline["values"] == expected_values
    assert sparkline["original_point_count"] == expected_count
    assert 1000.0 in sparkline["values"]
    assert -5.0 in sparkline["values"]
    assert len(sparkline["values"]) <= SPARKLINE_MAX_POINTS
    assert sparkline["values"][0] == values[0]
    assert sparkline["values"][-1] == values[-1]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("values", "expected_times"),
    [
        pytest.param(
            [1.0, *([5.0] * 39), 9.0],
            [
                0.0,
                0.5,
                1.5,
                2.5,
                3.5,
                4.5,
                5.5,
                6.5,
                7.5,
                8.5,
                9.5,
                10.5,
                11.5,
                12.5,
                13.5,
                14.5,
                15.5,
                16.5,
                17.5,
                18.5,
                20.0,
            ],
            id="41-points",
        ),
        pytest.param(
            [5.0] * 57,
            [
                0.0,
                0.5,
                1.5,
                3.0,
                4.5,
                6.0,
                7.5,
                9.0,
                10.5,
                12.0,
                13.5,
                14.5,
                16.0,
                17.5,
                19.0,
                20.5,
                22.0,
                23.5,
                25.0,
                26.5,
                28.0,
            ],
            id="57-points",
        ),
        pytest.param(
            [0.0, *([5.0] * 36), -5.0, 1000.0, 1000.0, 0.0],
            [
                0.0,
                0.5,
                1.5,
                2.5,
                3.5,
                4.5,
                5.5,
                6.5,
                7.5,
                8.5,
                9.5,
                10.5,
                11.5,
                12.5,
                13.5,
                14.5,
                15.5,
                16.5,
                17.5,
                18.5,
                19.0,
                20.0,
            ],
            id="41-points-with-a-bucket-maximum-tie",
        ),
    ],
)
def test_summary_sparkline_uses_hand_computed_buckets(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    values: list[float],
    expected_times: list[float],
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get("/api/runs/summary", params=[("ids", run_id), ("sparkline", code)])

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == expected_times
    assert sparkline["original_point_count"] == len(values)


@pytest.mark.integration
@pytest.mark.parametrize(
    "values",
    [
        pytest.param([0.0, 0.5], id="two-points"),
        pytest.param([index * 0.5 for index in range(40)], id="forty-points"),
        pytest.param([float(index * index) for index in range(12)], id="twelve-squares"),
    ],
)
def test_summary_sparkline_keeps_an_uncapped_series_whole(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    values: list[float],
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", run_id), ("sparkline", code)],
        )

    assert response.status_code == 200, response.text
    assert response.json()["runs"][0]["sparkline"] == {
        "times": [index * 0.5 for index in range(len(values))],
        "values": values,
        "original_point_count": len(values),
    }


@pytest.mark.integration
def test_summary_sparkline_ignores_rows_without_a_number(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    rng = random.Random(45)
    values = [rng.uniform(0, 100) for _ in range(45)]
    times = [index * 0.5 for index in range(len(values))]
    expected_times, expected_values, expected_count = downsample_series(
        times, values, SPARKLINE_MAX_POINTS
    )
    run_id, code = _seed_sparkline_rows(
        guarded_database.database_url,
        values,
        text_rows=3,
        nan_rows=1,
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", run_id), ("sparkline", code)],
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == expected_times
    assert sparkline["values"] == expected_values
    assert sparkline["original_point_count"] == expected_count == 45


@pytest.mark.integration
def test_run_summary_refuses_a_unit_only_half_the_rows_carry(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["half_united"]),
                ("columns", "metric:summary_half:last"),
                ("sparkline", "summary_half"),
            ],
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["columns"] == [
        {
            "code": "summary_half",
            "name": "Summary Half United",
            "aggregation": "last",
            "unit": None,
        }
    ]
    metric = payload["runs"][0]["metrics"][0]
    assert metric["value"] is None
    assert metric["unit"] is None
    assert payload["runs"][0]["sparkline"] is None


# The trend column's header prints the headline metric's unit, so the headline has to reach
# the aggregation scan even when nobody asked for it as a column.
@pytest.mark.integration
def test_run_summary_resolves_the_headline_unit_without_a_matching_column(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", ids["visible"]), ("sparkline", "summary_titer")],
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["columns"] == []
    assert payload["sparkline_metric"] == {
        "code": "summary_titer",
        "name": "Summary Titer",
        "unit": "g/L",
    }


@pytest.mark.integration
def test_summary_headline_skips_a_nan_only_candidate(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, nan_code, real_code = _seed_nan_headline_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", run_id),
                ("columns", f"metric:{nan_code}:max"),
                ("sparkline", f"{nan_code},{real_code}"),
            ],
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["sparkline_metric"]["code"] == real_code
    assert payload["runs"][0]["metrics"][0]["value"] is None
    assert payload["runs"][0]["sparkline"]["values"] == [2.0, 4.0, 8.0]


@pytest.mark.integration
def test_run_summary_omits_runs_the_caller_cannot_see(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_summary_rows(guarded_database.database_url)
    unknown = str(uuid4())

    with TestClient(app) as client:
        hidden = client.get(
            "/api/runs/summary",
            params=[("ids", ids["hidden"]), ("sparkline", "summary_vcd")],
        )
        missing = client.get(
            "/api/runs/summary",
            params=[("ids", unknown), ("sparkline", "summary_vcd")],
        )

        assert hidden.status_code == missing.status_code == 200
        assert hidden.json() == missing.json()
        assert hidden.json()["runs"] == []
        assert ids["hidden"] not in hidden.text

        mixed = client.get(
            "/api/runs/summary",
            params=[("ids", ids["visible"]), ("ids", ids["hidden"])],
        )
        assert mixed.status_code == 200
        assert [entry["run_id"] for entry in mixed.json()["runs"]] == [ids["visible"]]


@pytest.mark.integration
def test_run_summary_cost_does_not_scale_with_the_page(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_summary_rows(guarded_database.database_url)

    from app.db.database import engine as app_engine

    params = [
        ("columns", "metric:summary_titer:last"),
        ("columns", "metric:summary_vcd:max"),
        ("sparkline", "absent_code,summary_vcd"),
    ]
    with TestClient(app) as client:
        with _count_statements(app_engine) as one_run:
            client.get("/api/runs/summary", params=[("ids", ids["visible"]), *params])
        one_run_selects = _read_statements(one_run)

        with _count_statements(app_engine) as two_runs:
            client.get(
                "/api/runs/summary",
                params=[("ids", ids["visible"]), ("ids", ids["empty"]), *params],
            )
        two_run_selects = _read_statements(two_runs)

    assert len(one_run_selects) == 12
    assert len(two_run_selects) == len(one_run_selects)


@pytest.mark.integration
def test_run_summary_rejects_more_runs_than_a_page_holds(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", str(uuid4())) for _ in range(51)],
        )

    assert response.status_code == 422


@pytest.mark.integration
def test_run_list_default_science_excludes_bad_extrema(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, [2.0, 3.0, 4.0])
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == code))
        db.add(
            Measurement(
                id=uuid4(),
                run_id=UUID(run_id),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                measurement_type_id=metric.id,
                measurement_type_version=1,
                time_hours=1000.0,
                quality="bad",
                value_numeric=1_000_000.0,
            )
        )
        establish_scientific_read_fixture(
            db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
        )
        refresh_run_temporal_boundaries(db, db.get(Run, UUID(run_id)))
        db.commit()
    with TestClient(app) as client:
        summary = client.get(
            "/api/runs/summary",
            params=[
                ("ids", run_id),
                ("sparkline", code),
                ("columns", f"metric:{code}:max"),
            ],
        )
        runs = client.get("/api/runs")
    engine.dispose()
    assert summary.status_code == runs.status_code == 200
    row = summary.json()["runs"][0]
    assert row["metrics"][0]["value"] == 4.0
    assert row["sparkline"]["values"] == [2.0, 3.0, 4.0]
    assert row["sparkline"]["original_point_count"] == 3
    assert row["quality"]["bad"] == 1
    listed = next(run for run in runs.json()["runs"] if run["id"] == run_id)
    assert listed["duration_hours"] == 1.0


def _glucose_summary(client, monkeypatch, run_id: str) -> dict:
    auth = ingest_session("viewer")
    response = client.get(
        "/api/runs/summary",
        params=[
            ("ids", run_id),
            ("columns", "metric:glucose:max"),
            ("columns", "metric:glucose:last"),
            ("sparkline", "glucose"),
        ],
        headers={"Authorization": auth},
    )
    assert response.status_code == 200, response.text
    return response.json()["runs"][0]


@pytest.mark.integration
def test_run_summary_reads_points_as_curation_left_them(
    requires_postgres, client, monkeypatch, tmp_path: Path
):
    prepare_catalog()
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    before = _glucose_summary(client, monkeypatch, payload["run_id"])

    curation = Curation(client, monkeypatch)
    curation.mark("mark-invalid", _point(source_id, GLUCOSE, 1))
    curation.edit(_point(source_id, GLUCOSE, 0), 14.0)
    after = _glucose_summary(client, monkeypatch, payload["run_id"])

    assert [metric["value"] for metric in before["metrics"]] == [15.0, 15.0]
    assert before["sparkline"]["values"] == [13.0, 15.0]
    assert after["quality"] == {
        **before["quality"],
        "good": before["quality"]["good"] - 1,
        "bad": before["quality"]["bad"] + 1,
    }
    assert [metric["value"] for metric in after["metrics"]] == [14.0, 14.0]
    assert after["sparkline"] == {"times": [0.0], "values": [14.0], "original_point_count": 1}


@pytest.mark.integration
def test_summary_fetches_only_the_winning_trend_and_columns_that_need_points(
    requires_postgres, client, monkeypatch, tmp_path
):
    prepare_catalog()
    adopt_default_units({"temperature": "C"})
    payload = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        content="Time (h),Glucose (g/L),Temperature (C)\n0,13,23\n2,15,25\n",
    )
    headers = {"Authorization": ingest_session("viewer")}
    fetched = []
    fetch = run_summaries.fetch_stored_channels

    def observe(*args, **kwargs):
        rows = fetch(*args, **kwargs)
        fetched.extend(item.metric_code for item in rows)
        return rows

    monkeypatch.setattr(run_summaries, "fetch_stored_channels", observe)
    params = [("ids", payload["run_id"])]

    def summary(extra):
        response = client.get("/api/runs/summary", params=params + extra, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["runs"][0]

    trend = summary([("sparkline", "glucose,temperature")])
    assert trend["sparkline"]["values"] == [13, 15]
    assert fetched == ["glucose"]
    fetched.clear()
    columns = [
        ("columns", f"metric:glucose:{aggregation}") for aggregation in ["min", "max", "last"]
    ]
    values = summary(columns)["metrics"]
    assert [metric["value"] for metric in values] == [13, 15, 15]
    assert values[2]["tie_count"] == 1
    assert not fetched
    mean = summary([*columns, ("columns", "metric:glucose:mean")])
    assert mean["metrics"][:3] == values
    assert mean["metrics"][3]["value"] == 14
    assert fetched == ["glucose"]

    fetched.clear()
    source = payload["data_source_id"]
    Curation(client, monkeypatch).mark(
        "mark-invalid", _point(source, GLUCOSE, 0), _point(source, GLUCOSE, 1)
    )
    replacement = summary([*columns, ("sparkline", "glucose,temperature")])
    assert replacement["sparkline"]["values"] == [23, 25]
    assert replacement["metrics"][2]["unavailable_reason"] == "no_numeric_measurements"
    assert replacement["metrics"][2]["tie_count"] == 0
    assert fetched == ["glucose", "temperature"]
