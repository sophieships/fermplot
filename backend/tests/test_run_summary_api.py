"""Coverage for the run summary route: parsing, cost bounds and workspace scoping."""

from __future__ import annotations

import random
import time
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Query, Session

from app.api.endpoints.runs import _parse_summary_columns, _summary_quality_counts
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
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.runs import MAX_SUMMARY_COLUMNS, SPARKLINE_MAX_POINTS
from app.services.downsample import downsample_series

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
                )
                for index in range(nan_rows)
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
                    )
                    for index, value in enumerate(values)
                )
            db.commit()
            return str(run.id), nan_code, real_code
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


def _read_statements(statements: list[str]) -> list[str]:
    """Keep SELECT statements, including those introduced by a CTE."""
    return [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith(("SELECT", "WITH"))
    ]


def _vacuum_until_all_visible(connection, table: str, *, attempts: int = 40) -> None:
    """VACUUM ``table`` until every heap page is marked all-visible.

    The covering-index assertion only holds when an Index Only Scan can skip heap
    fetches. A concurrent backend holding an older snapshot (typically autoanalyze
    triggered by the seed's bulk inserts) stops VACUUM from setting the visibility
    map, and with ``relallvisible = 0`` the covering index costs the same as any
    other ``run_id`` index, so the planner's choice becomes a tie.
    """
    relpages = relallvisible = 0
    for _ in range(attempts):
        connection.exec_driver_sql(f"VACUUM (ANALYZE) {table}")
        relpages, relallvisible = connection.exec_driver_sql(
            "SELECT relpages, relallvisible FROM pg_class WHERE relname = %s",
            (table,),
        ).one()
        if relpages > 0 and relallvisible >= relpages:
            return
        time.sleep(0.25)
    pytest.fail(f"{table} never became all-visible ({relallvisible}/{relpages} pages)")


@pytest.mark.integration
def test_run_summary_quality_counts_are_index_only(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """The grouped quality count is covered by the run-quality index."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_summary_rows(guarded_database.database_url)
    engine = create_engine(guarded_database.database_url)
    queries: list[Query] = []

    class CapturingQuery(Query):
        def all(self) -> list:
            queries.append(self)
            return []

    access = WorkspaceAccess(
        id=DEVELOPMENT_SANDBOX_ID,
        slug="development-sandbox",
        name="Development Sandbox",
        role="viewer",
    )
    actor = Principal(
        id=UUID("00000000-0000-0000-0000-000000000301"),
        display_name="Summary Viewer",
        principal_type="user",
        roles=[],
        workspaces=[access],
        active_workspace=access,
    )

    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            _vacuum_until_all_visible(connection, "measurements")

        with Session(engine, query_cls=CapturingQuery) as db:
            _summary_quality_counts(db, actor, [UUID(ids["visible"])])
            assert len(queries) == 1
            compiled = queries[0].statement.compile(
                bind=db.get_bind(),
                compile_kwargs={"literal_binds": True},
            )
            db.execute(text("SET LOCAL enable_seqscan = off"))
            db.execute(text("SET LOCAL enable_bitmapscan = off"))
            document = db.execute(text(f"EXPLAIN (FORMAT JSON) {compiled}")).scalar_one()
    finally:
        engine.dispose()

    nodes = [document[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        if node.get("Node Type") == "Index Only Scan" and node.get("Index Name") == (
            "idx_measurements_run_quality"
        ):
            break
        nodes.extend(node.get("Plans", []))
    else:
        pytest.fail(f"quality-count plan did not use the covering index: {document}")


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


@pytest.mark.integration
def test_run_summary_counts_a_legacy_row_without_a_type(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_summary_rows(guarded_database.database_url)
    legacy_last = 987.65

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            # This disposable clone recreates a legacy row without weakening the
            # current production schema's type-id requirement.
            db.execute(
                text(
                    "ALTER TABLE measurements "
                    "ALTER COLUMN measurement_type_id DROP NOT NULL"
                )
            )
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=UUID(ids["visible"]),
                    measurement_type_id=None,
                    measurement_metadata={"variable_name": "summary_vcd"},
                    time_hours=float(SERIES_POINTS + 1),
                    quality="good",
                    value_numeric=legacy_last,
                )
            )
            db.commit()
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", ids["visible"]),
                ("columns", "metric:summary_vcd:last"),
                ("sparkline", "summary_vcd"),
            ],
        )

    assert response.status_code == 200, response.text
    run = response.json()["runs"][0]
    assert run["metrics"][0]["value"] == pytest.approx(legacy_last)
    assert run["sparkline"]["original_point_count"] == SERIES_POINTS + 1


@pytest.mark.integration
@pytest.mark.parametrize("n", [41, 57, 100, 240])
def test_summary_sparkline_matches_the_python_decimator(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    n: int,
):
    """SQL buckets retain exactly the samples selected by the shared helper."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
def test_summary_sparkline_uses_hand_computed_41_point_buckets(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Thirty-nine interiors form eighteen 2-row buckets and one 3-row bucket.

    Interior starts are 0, 2, 4, ..., 36. Equal values make the earliest row both
    extrema, yielding full-series indices 0, 1, 3, 5, ..., 37, 40.
    """
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    values = [1.0, *([5.0] * 39), 9.0]
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary", params=[("ids", run_id), ("sparkline", code)]
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == [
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
    ]
    assert len(sparkline["times"]) == 21
    assert sparkline["original_point_count"] == 41


@pytest.mark.integration
def test_summary_sparkline_uses_hand_computed_57_point_buckets(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Equal interiors use boundaries 0,2,5,8,11,14,17,20,23,26,28,31,34,
    37,40,43,46,49,52,55.

    The bucket sizes are 2, then eight 3s, then 2, then nine 3s. Earliest ties
    therefore yield full-series indices 0,1,3,6,...,50,53,56.
    """
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id, code = _seed_sparkline_rows(
        guarded_database.database_url,
        [5.0] * 57,
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary", params=[("ids", run_id), ("sparkline", code)]
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == [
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
    ]
    assert [int(time * 2) for time in sparkline["times"]] == [
        0,
        1,
        3,
        6,
        9,
        12,
        15,
        18,
        21,
        24,
        27,
        29,
        32,
        35,
        38,
        41,
        44,
        47,
        50,
        53,
        56,
    ]
    assert sparkline["original_point_count"] == 57


@pytest.mark.integration
@pytest.mark.parametrize(
    "expected_times",
    [
        [0.0, 0.5],
        [
            0.0,
            0.5,
            1.0,
            1.5,
            2.0,
            2.5,
            3.0,
            3.5,
            4.0,
            4.5,
            5.0,
            5.5,
            6.0,
            6.5,
            7.0,
            7.5,
            8.0,
            8.5,
            9.0,
            9.5,
            10.0,
            10.5,
            11.0,
            11.5,
            12.0,
            12.5,
            13.0,
            13.5,
            14.0,
            14.5,
            15.0,
            15.5,
            16.0,
            16.5,
            17.0,
            17.5,
            18.0,
            18.5,
            19.0,
            19.5,
        ],
    ],
)
def test_summary_sparkline_keeps_hand_computed_uncapped_series(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    expected_times: list[float],
):
    """Two rows and exactly the point cap bypass buckets, retaining every index."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id, code = _seed_sparkline_rows(
        guarded_database.database_url,
        expected_times,
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary", params=[("ids", run_id), ("sparkline", code)]
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == expected_times
    assert sparkline["values"] == expected_times
    assert sparkline["original_point_count"] == len(expected_times)


@pytest.mark.integration
def test_summary_sparkline_breaks_bucket_maximum_ties_early(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """The final 3-row bucket spans indices 37-39 with maxima tied at 38 and 39.

    Its minimum is index 37 and its earlier maximum is 38, so index 39 is omitted.
    """
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    values = [5.0] * 41
    values[0] = values[-1] = 0.0
    values[37] = -5.0
    values[38] = values[39] = 1000.0
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary", params=[("ids", run_id), ("sparkline", code)]
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline["times"] == [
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
    ]
    assert sparkline["original_point_count"] == 41
    assert 19.0 in sparkline["times"]
    assert 19.5 not in sparkline["times"]


@pytest.mark.integration
def test_summary_sparkline_keeps_a_short_series_whole(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A series under the point cap is returned intact and in order."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    values = [float(index * index) for index in range(12)]
    times = [index * 0.5 for index in range(len(values))]
    run_id, code = _seed_sparkline_rows(guarded_database.database_url, values)

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", run_id), ("sparkline", code)],
        )

    assert response.status_code == 200, response.text
    sparkline = response.json()["runs"][0]["sparkline"]
    assert sparkline == {
        "times": times,
        "values": values,
        "original_point_count": len(values),
    }


@pytest.mark.integration
def test_summary_sparkline_ignores_rows_without_a_number(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Text-only measurements do not enter counts or extrema buckets."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
def test_summary_headline_skips_a_nan_only_candidate(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """NaN-only rows neither establish presence nor produce aggregate values."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    run_id, nan_code, real_code = _seed_nan_headline_rows(
        guarded_database.database_url
    )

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
        one_run_selects = _read_statements(one_run)

        with _count_statements(app_engine) as two_runs:
            client.get(
                "/api/runs/summary",
                params=[("ids", ids["visible"]), ("ids", ids["empty"]), *params],
            )
        two_run_selects = _read_statements(two_runs)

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
