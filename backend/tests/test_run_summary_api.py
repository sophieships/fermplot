"""Coverage for the run summary route: parsing, cost bounds and workspace scoping."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.api.endpoints.runs import _parse_summary_columns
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
from app.schemas.runs import MAX_SUMMARY_COLUMNS, SPARKLINE_MAX_POINTS

# How many points each seeded run carries for the headline metric. Comfortably past
# SPARKLINE_MAX_POINTS, so the decimation is actually exercised.
SERIES_POINTS = 240


class TestSummaryColumnParsing:
    """The column spec is a wire format, so a malformed one is a 422, never a guess."""

    def test_parses_metric_columns(self):
        assert _parse_summary_columns(["metric:titer:last", "metric:vcd:max"]) == [
            ("titer", "last"),
            ("vcd", "max"),
        ]

    def test_drops_a_repeated_column(self):
        """The same column twice is one column, not two identical ones."""
        assert _parse_summary_columns(["metric:titer:last", "metric:titer:last"]) == [
            ("titer", "last")
        ]

    @pytest.mark.parametrize(
        "spec",
        ["titer:last", "metric:titer", "metric::last", "metric:titer:median"],
    )
    def test_rejects_a_malformed_spec(self, spec: str):
        with pytest.raises(HTTPException) as error:
            _parse_summary_columns([spec])
        assert error.value.status_code == 422

    def test_rejects_more_columns_than_a_page_can_show(self):
        """Every column is a grouped scan, so the count is a cost bound, not a style rule."""
        specs = [f"metric:metric_{index}:last" for index in range(MAX_SUMMARY_COLUMNS + 1)]
        with pytest.raises(HTTPException) as error:
            _parse_summary_columns(specs)
        assert error.value.status_code == 422


def _seed_summary_rows(database_url: str) -> dict[str, str]:
    """One visible run with real measurements, and one hidden run that must not leak.

    Plus an empty run, for the "why is this blank" cell, and a run whose rows are only
    half united, for the unit the column refuses to guess.
    """
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)

            # The reference seed already carries g/L, and `units.symbol` is unique.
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
            # Two unconfirmed mappings on the run with no measurements: the quality cell
            # says why it is empty rather than showing a zero it does not have.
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
                    # One suspect and one bad row per run, so the counts are not all-good.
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
            db.commit()
            return {
                "visible": str(visible.id),
                "hidden": str(hidden.id),
                "empty": str(empty.id),
                "half_united": str(half_united.id),
            }
    finally:
        engine.dispose()


@contextmanager
def _count_statements(engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.mark.integration
def test_run_summary_reports_quality_trend_and_metric_columns(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """The three things the runs list cannot read off a run row."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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

        # The headline metric is resolved once for the page, so the column has one
        # honest header: the first candidate any requested run carries.
        assert payload["sparkline_metric"]["code"] == "summary_vcd"
        assert payload["columns"] == [
            {
                "code": "summary_titer",
                "name": "Summary Titer",
                "aggregation": "last",
                "unit": "g/L",
            },
            {"code": "summary_vcd", "name": "Summary VCD", "aggregation": "max", "unit": None},
        ]

        by_run = {entry["run_id"]: entry for entry in payload["runs"]}
        assert set(by_run) == {ids["visible"], ids["empty"]}

        visible = by_run[ids["visible"]]
        assert visible["quality"] == {
            "good": SERIES_POINTS - 2 + 2,
            "suspect": 1,
            "bad": 1,
        }
        # `last` is the value at the largest curated time, not the largest value.
        assert visible["metrics"][0]["value"] == pytest.approx(14.82)
        assert visible["metrics"][0]["unit"] == "g/L"
        assert visible["metrics"][1]["value"] == pytest.approx(SERIES_POINTS - 1)
        sparkline = visible["sparkline"]
        assert sparkline["original_point_count"] == SERIES_POINTS
        assert len(sparkline["times"]) <= SPARKLINE_MAX_POINTS
        # Extrema survive the decimation, which is the whole point of the min/max helper.
        assert sparkline["values"][0] == pytest.approx(0.0)
        assert sparkline["values"][-1] == pytest.approx(SERIES_POINTS - 1)

        # A run with nothing ingested reports zeroes *and* the reason there are zeroes.
        empty = by_run[ids["empty"]]
        assert empty["quality"] == {"good": 0, "suspect": 0, "bad": 0}
        assert empty["mappings_to_review"] == 2
        assert empty["sparkline"] is None
        assert [metric["value"] for metric in empty["metrics"]] == [None, None]


# Two symbols under one metric is a mapping problem, and so is half the rows carrying
# none — the aggregate would otherwise report the one unit it found and the column would
# print a unit half its figures were never measured in.
@pytest.mark.integration
def test_run_summary_refuses_a_unit_only_half_the_rows_carry(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["half_united"]),
                ("columns", "metric:summary_half:last"),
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
    # The figure is still reported: it is the unit that is unknown, not the value.
    metric = payload["runs"][0]["metrics"][0]
    assert metric["value"] == pytest.approx(2.5)
    assert metric["unit"] is None


# The trend column's header prints the headline metric's unit, so the headline has to
# reach the aggregation scan even when nobody asked for it as a column.
@pytest.mark.integration
def test_run_summary_resolves_the_headline_unit_without_a_matching_column(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
def test_summary_headline_comes_from_the_aggregate_scan(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """The first candidate represented in aggregate keys becomes the headline."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["visible"]),
                ("sparkline", "absent_code,summary_vcd"),
            ],
        )

    assert response.status_code == 200, response.text
    assert response.json()["sparkline_metric"]["code"] == "summary_vcd"


@pytest.mark.integration
def test_run_summary_omits_runs_the_caller_cannot_see(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A hidden run and a run that does not exist have to be indistinguishable."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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

        # And a mixed request answers for the visible half only, without saying so.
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
    """One grouped scan per aggregation family, never one query per run."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
        one_run_selects = [
            statement for statement in one_run if statement.lstrip().upper().startswith("SELECT")
        ]

        with _count_statements(app_engine) as two_runs:
            client.get(
                "/api/runs/summary",
                params=[("ids", ids["visible"]), ("ids", ids["empty"]), *params],
            )
        two_run_selects = [
            statement for statement in two_runs if statement.lstrip().upper().startswith("SELECT")
        ]

    assert len(one_run_selects) == 9
    assert len(two_run_selects) == len(one_run_selects)


@pytest.mark.integration
def test_run_summary_rejects_more_runs_than_a_page_holds(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Fifty is the list's page size; past it the route refuses rather than scans."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    _seed_summary_rows(guarded_database.database_url)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", str(uuid4())) for _ in range(51)],
        )

    assert response.status_code == 422
