"""Coverage for the run summary route: parsing, cost bounds and workspace scoping."""

from __future__ import annotations

import random
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.database import engine as app_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    DataSource,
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
from tests.scientific_read_fixtures import (
    FixtureReading,
    establish_scientific_read_fixture,
)
from tests.test_curation_reprocess import _point, _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE, Curation
from tests.unit_resolution_support import adopt_default_units, ingest_session, prepare_catalog

# Points per seeded run for the headline metric; past SPARKLINE_MAX_POINTS so decimation runs.
SERIES_POINTS = 240
NAN_ONLY = "summary_nan_only"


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

            readings = []
            for run, workspace_id in (
                (visible, DEVELOPMENT_SANDBOX_ID),
                (hidden, COMPANY_HISTORY_ID),
            ):
                for index in range(SERIES_POINTS):
                    quality = "good"
                    if index == 3:
                        quality = "suspect"
                    elif index == 7:
                        quality = "bad"
                    readings.append(
                        FixtureReading(
                            workspace_id=workspace_id,
                            run_id=run.id,
                            measurement_type_id=vcd.id,
                            measurement_type_version=1,
                            time_hours=float(index),
                            quality=quality,
                            value_numeric=float(index),
                        )
                    )
                readings.append(
                    FixtureReading(
                        workspace_id=workspace_id,
                        run_id=run.id,
                        measurement_type_id=titer.id,
                        measurement_type_version=1,
                        unit_id=gram_per_litre.id,
                        time_hours=SERIES_POINTS - 1.0,
                        quality="good",
                        value_numeric=14.82,
                    )
                )
                readings.append(
                    FixtureReading(
                        workspace_id=workspace_id,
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
                readings.append(
                    FixtureReading(
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=half_united.id,
                        measurement_type_id=half.id,
                        measurement_type_version=1,
                        unit_id=unit_id,
                        time_hours=0.0 if unit_id is None else 1.0,
                        quality="good",
                        value_numeric=2.5,
                    )
                )
            establish_scientific_read_fixture(db, readings=readings)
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
    """Seed one run with a numeric headline series and, given NaN rows, a NaN-only metric."""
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
            readings = [
                FixtureReading(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=index * 0.5,
                    quality="good",
                    value_numeric=value,
                )
                for index, value in enumerate(values)
            ]
            readings.extend(
                FixtureReading(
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
            readings.extend(
                FixtureReading(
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
            if nan_rows:
                nan_metric = MeasurementType(
                    id=uuid4(), code=NAN_ONLY, name="NaN Only", current_version=1
                )
                db.add(nan_metric)
                db.flush()
                readings.append(
                    FixtureReading(
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=run.id,
                        measurement_type_id=nan_metric.id,
                        measurement_type_version=1,
                        time_hours=0.0,
                        quality="good",
                        value_numeric=float("nan"),
                        value_condition="nan",
                    )
                )
            establish_scientific_read_fixture(db, readings=readings)
            db.commit()
            return str(run.id), code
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
def test_run_summary_reports_quality_trend_metric_columns_and_units(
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

        titer = client.get(
            "/api/runs/summary",
            params=[("ids", ids["visible"]), ("sparkline", "summary_titer")],
        ).json()
        assert titer["columns"] == []
        assert titer["sparkline_metric"] == {
            "code": "summary_titer",
            "name": "Summary Titer",
            "unit": "g/L",
        }

        half = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["half_united"]),
                ("columns", "metric:summary_half:last"),
                ("sparkline", "summary_half"),
            ],
        ).json()
        assert half["columns"] == [
            {
                "code": "summary_half",
                "name": "Summary Half United",
                "aggregation": "last",
                "unit": None,
            }
        ]
        [metric] = half["runs"][0]["metrics"]
        assert (metric["value"], metric["unit"]) == (None, None)
        assert half["runs"][0]["sparkline"] is None


@pytest.mark.integration
def test_summary_trend_ignores_rows_and_metrics_without_a_number(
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
            params=[
                ("ids", run_id),
                ("columns", f"metric:{NAN_ONLY}:max"),
                ("sparkline", f"{NAN_ONLY},{code}"),
            ],
        )

    assert response.status_code == 200, response.text
    assert response.json()["sparkline_metric"]["code"] == code
    assert response.json()["runs"][0]["metrics"][0]["value"] is None
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == expected_times
    assert sparkline["values"] == expected_values
    assert sparkline["original_point_count"] == expected_count == 45


@pytest.mark.integration
def test_run_summary_omits_hidden_runs_and_reads_a_page_in_constant_statements(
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
        over_a_page = client.get(
            "/api/runs/summary", params=[("ids", str(uuid4())) for _ in range(51)]
        )
        assert over_a_page.status_code == 422

        params = [
            ("columns", "metric:summary_titer:last"),
            ("columns", "metric:summary_vcd:max"),
            ("sparkline", "absent_code,summary_vcd"),
        ]
        with _count_statements(app_engine) as one_run:
            client.get("/api/runs/summary", params=[("ids", ids["visible"]), *params])
        with _count_statements(app_engine) as two_runs:
            client.get(
                "/api/runs/summary",
                params=[("ids", ids["visible"]), ("ids", ids["empty"]), *params],
            )
    assert len(_read_statements(one_run)) == 12
    assert len(_read_statements(two_runs)) == 12


@pytest.mark.integration
def test_run_list_default_science_excludes_bad_extrema(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, [2.0, 3.0, 4.0])
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
        establish_scientific_read_fixture(
            db,
            readings=[
                FixtureReading(
                    run_id=UUID(run_id),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=1000.0,
                    quality="bad",
                    value_numeric=1_000_000.0,
                )
            ],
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
