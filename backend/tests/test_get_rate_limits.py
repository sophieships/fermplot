"""Tests for data rate limits on backend GET endpoints."""

import inspect
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.pool import StaticPool

from app.api.endpoints import curation, data, docs, ingestion, metrics, runs, settings
from app.services import series_queries
from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from tests.test_runs_api import _test_acquisition
from uuid import uuid5, NAMESPACE_URL
from app.db.database import get_db, get_scientific_db
from app.main import app
from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementType,
    MetricHierarchy,
    Run,
    RunEvent,
    UploadedFile,
)
from app.models.settings import SystemSetting
from app.schemas.auth import Principal
from app.services.retained_measurements import (
    RetainedMeasurementResult,
    RetainedMeasurementRow,
    RetainedSeriesMetadata,
)

CURATION_RUN_ID = uuid4()
# The runs endpoints reject a malformed id with the generic 404 before it reaches Postgres.
RATE_LIMIT_RUN_ID = uuid4()


class FakeQuery:
    """Minimal SQLAlchemy-like query object for endpoint tests."""

    def __init__(self, *, result=None, items=None):
        self._result = result
        self._items = list(items or [])

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def distinct(self, *args, **kwargs):
        return self

    def offset(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def count(self):
        return len(self._items)

    def all(self):
        return self._items

    def first(self):
        return self._result


class FakeDB:
    """Minimal database session with model-based query dispatch."""

    def __init__(self, *, query_map=None, get_map=None, column_map=None):
        self._query_map = query_map or {}
        self._get_map = get_map or {}
        self._column_map = column_map or {}

    def query(self, *models):
        key = models[0] if len(models) == 1 else models
        # A query for one column dispatches by column name. A mapped attribute cannot be a
        # dict key here: looking any key up compares against it, and each comparison builds
        # a SQL expression, which makes every request measurably slower.
        column = getattr(key, "key", None) if len(models) == 1 else None
        if column in self._column_map:
            return self._column_map[column]
        if (
            key not in self._query_map
            and isinstance(key, tuple)
            and Run in self._query_map
            and {"id", "name", "status", "created_at"}.issubset(
                {getattr(model, "name", None) for model in key}
            )
        ):
            return self._query_map[Run]
        if key not in self._query_map:
            raise AssertionError(f"Unexpected query for {key!r}")
        return self._query_map[key]

    def get(self, model, identifier):
        key = (model, identifier)
        if key in self._get_map:
            return self._get_map[key]
        if model in self._get_map:
            return self._get_map[model]
        raise AssertionError(f"Unexpected get for {model!r} / {identifier!r}")


@dataclass(frozen=True)
class RateLimitCase:
    """Single GET route that should enforce the data rate limit."""

    name: str
    path: str
    setup_name: str


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="rate-limit-tester",
        principal_type="service",
        roles=["admin"],
    )


def _build_data_db() -> FakeDB:
    file_id = "file-1"
    file_record = SimpleNamespace(
        id=file_id,
        filename="example.csv",
        upload_metadata={"source": "test"},
    )
    rows = [
        (
            SimpleNamespace(
                time_hours=0.0,
                value_numeric=1.0,
                measurement_metadata={
                    "variable_name": "legacy_od600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            SimpleNamespace(code="od600", name="OD600"),
        ),
        (
            SimpleNamespace(
                time_hours=1.0,
                value_numeric=1.5,
                measurement_metadata={
                    "variable_name": "legacy_od600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            SimpleNamespace(code="od600", name="OD600"),
        ),
    ]
    return FakeDB(
        query_map={
            UploadedFile: FakeQuery(result=file_record),
            (Measurement, MeasurementType): FakeQuery(items=rows),
        }
    )


def _build_runs_db() -> FakeDB:
    now = datetime.now(timezone.utc)
    run_id = RATE_LIMIT_RUN_ID
    run = SimpleNamespace(
        id=run_id,
        name="Run 1",
        description="Test run",
        status="completed",
        data_revision=0,
        timezone="UTC",
        origin_ts_utc=None,
        origin_kind=None,
        run_start_ts_utc=now,
        run_end_ts_utc=now,
        run_metadata={"source": "test"},
        experiment_id=None,
        program=None,
        site=None,
        scale_l=None,
        organism=None,
        product=None,
        model_key=None,
        operation_mode=None,
        anomaly_profile=None,
        campaign=None,
        seed=None,
        tags=None,
        created_at=now,
        updated_at=now,
    )
    measurements = [
        (
            SimpleNamespace(
                id=uuid4(),
                run_id=run_id,
                time_hours=0.0,
                ts_utc=None,
                value_numeric=0.8,
                quality="good",
                measurement_metadata={
                    "variable_name": "legacy_od600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            SimpleNamespace(code="od600", name="OD600"),
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                run_id=run_id,
                time_hours=1.0,
                ts_utc=None,
                value_numeric=1.2,
                quality="good",
                measurement_metadata={
                    "variable_name": "legacy_od600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            SimpleNamespace(code="od600", name="OD600"),
        ),
    ]
    events = [
        SimpleNamespace(
            id=uuid4(),
            event_type="inoculation",
            event_ts_utc=now,
            time_source="manual",
            description="Seeded",
            created_at=now,
            created_by="tester",
        )
    ]
    return FakeDB(
        query_map={
            Run: FakeQuery(result=run, items=[run]),
            (Measurement, MeasurementType): FakeQuery(items=measurements),
            RunEvent: FakeQuery(items=events),
        },
        # The run-data duplicate-time warning reads each canonical job's summary.
        column_map={"step_details": FakeQuery(items=[])},
    )


def _setup_runs(monkeypatch: pytest.MonkeyPatch, _tmp_path: Path) -> FakeDB:
    monkeypatch.setattr(runs, "scientific_catalog_fingerprint", lambda db: "a" * 64)
    monkeypatch.setattr(runs, "read_catalog_epoch", lambda db: 0)
    monkeypatch.setattr(series_queries, "scientific_metric_definitions", lambda db: [])
    monkeypatch.setattr(
        runs,
        "read_run_companions",
        lambda db, run_id, **kwargs: {
            "samples": [],
            "assay_results": [],
            "events": [],
            "phases": [],
            "sample_total": 0,
            "assay_result_total": 0,
        },
    )
    db = _build_runs_db()
    measurement_rows = db._query_map[(Measurement, MeasurementType)].all()
    monkeypatch.setattr(
        series_queries,
        "select_retained_measurements",
        lambda *_args, **_kwargs: RetainedMeasurementResult(
            rows=tuple(
                RetainedMeasurementRow(
                    acquisition=_test_acquisition(measurement.run_id),
                    measurement_type_id=uuid5(NAMESPACE_URL, metric.code),
                    measurement_type_version=1,
                    unit_id=None,
                    method=None,
                    basis=None,
                    ineligibility_reason=None,
                    missing_absolute_count=0,
                    observation_origin={"kind": "manual_entry", "entry_id": measurement.id},
                    measurement_id=measurement.id,
                    run_id=str(measurement.run_id),
                    variable_name=metric.code,
                    variable_display_name=(
                        measurement.measurement_metadata["variable_display_name"]
                    ),
                    unit=measurement.measurement_metadata["unit_symbol"],
                    time_hours=measurement.time_hours,
                    ts_utc=measurement.ts_utc,
                    value_numeric=measurement.value_numeric,
                    quality=measurement.quality,
                    original_point_count=len(measurement_rows),
                )
                for measurement, metric in measurement_rows
            ),
            series_metadata=(
                RetainedSeriesMetadata(
                    run_id=str(RATE_LIMIT_RUN_ID),
                    variable_name="od600",
                    acquisition=_test_acquisition(RATE_LIMIT_RUN_ID),
                    measurement_type_id=uuid5(NAMESPACE_URL, "od600"),
                    measurement_type_version=1,
                    unit_id=None,
                    unit="AU",
                    method=None,
                    basis=None,
                    ineligibility_reason=None,
                    missing_absolute_count=0,
                    legacy_identity_count=0,
                    missing_time_count=0,
                    non_numeric_count=0,
                    plottable_count=len(measurement_rows),
                ),
            ),
            metadata_incomplete_counts={},
        ),
    )
    return db


def _build_metrics_db() -> FakeDB:
    now = datetime.now(timezone.utc)
    metric = SimpleNamespace(
        id=uuid4(),
        code="od600",
        name="OD600",
        description="Optical density",
        measurement_category="process_variable",
        default_unit_id=None,
        molar_mass=None,
        is_timeseries=True,
        alternative_names=[],
        valid_range_min=None,
        valid_range_max=None,
        is_active=True,
        is_reviewed=True,
        current_version=1,
        created_at=now,
        updated_at=now,
    )
    return FakeDB(
        query_map={
            MeasurementType: FakeQuery(result=metric, items=[metric]),
            (MetricHierarchy, MeasurementType): FakeQuery(items=[]),
        }
    )


def _build_settings_db() -> FakeDB:
    default_timezone = SimpleNamespace(
        key="default_timezone",
        value="UTC",
        description="Default import timezone",
    )
    return FakeDB(
        query_map={
            SystemSetting: FakeQuery(
                result=default_timezone,
                items=[default_timezone],
            )
        }
    )


def _build_ingestion_db() -> FakeDB:
    now = datetime.now(timezone.utc)
    run_id = "run-1"
    data_source = SimpleNamespace(id=uuid4(), run_id=run_id)
    run = SimpleNamespace(id=run_id)
    job = SimpleNamespace(
        id=uuid4(),
        data_source_id=data_source.id,
        status="completed",
        actor="tester",
        current_step="done",
        step_details={},
        error_message=None,
        error_detail=None,
        started_at=now,
        completed_at=now,
        created_at=now,
        updated_at=now,
    )
    return FakeDB(
        query_map={
            DataSource: FakeQuery(items=[data_source]),
            IngestionJob: FakeQuery(items=[job]),
            (IngestionJob, DataSource, Run, UploadedFile): FakeQuery(
                result=(job, data_source, run, None)
            ),
        },
        get_map={
            (IngestionJob, "job-1"): job,
        },
    )


def _build_curation_db() -> FakeDB:
    run_id = CURATION_RUN_ID
    workspace_id = uuid4()
    measurement_id = uuid4()
    action = SimpleNamespace(
        id=uuid4(),
        action_type="mark_invalid",
        status="applied",
        actor="curator",
        reason="Bad probe",
        note=None,
        affected_measurement_ids=[str(measurement_id)],
        target_identity=None,
        selection_query=None,
        before_state={},
        after_state={},
        audit_target_metadata={"measurement_count": 1},
        reversed_action_id=None,
        reversed_by_action_id=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    return FakeDB(
        query_map={
            CurationAction: FakeQuery(items=[action]),
        },
        get_map={
            (Run, run_id): SimpleNamespace(
                id=run_id,
                workspace_id=workspace_id,
            ),
        },
    )


def _setup_docs_schema(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    Table("runs", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)
    monkeypatch.setattr(docs, "engine", engine)
    return engine


def _setup_docs_database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    build_dir = tmp_path / "html"
    build_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)


def _setup_docs_assets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    build_dir = tmp_path / "html"
    asset_path = build_dir / "_static" / "app.css"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.write_text("body { color: black; }", encoding="utf-8")
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)


SETUPS = {
    "data": lambda monkeypatch, tmp_path: _build_data_db(),
    "runs": _setup_runs,
    "metrics": lambda monkeypatch, tmp_path: _build_metrics_db(),
    "settings": lambda monkeypatch, tmp_path: _build_settings_db(),
    "ingestion": lambda monkeypatch, tmp_path: _build_ingestion_db(),
    "curation": lambda monkeypatch, tmp_path: _build_curation_db(),
    "docs_schema": lambda monkeypatch, tmp_path: _setup_docs_schema(monkeypatch, tmp_path),
    "docs_database": lambda monkeypatch, tmp_path: _setup_docs_database(monkeypatch, tmp_path),
    "docs_assets": lambda monkeypatch, tmp_path: _setup_docs_assets(monkeypatch, tmp_path),
}


RATE_LIMIT_CASES = [
    RateLimitCase("data file", "/api/data/file-1", "data"),
    RateLimitCase("runs list", "/api/runs", "runs"),
    RateLimitCase("runs detail", f"/api/runs/{RATE_LIMIT_RUN_ID}", "runs"),
    RateLimitCase(
        "runs data",
        f"/api/runs/{RATE_LIMIT_RUN_ID}/data?series_representation=acquisition-v1",
        "runs",
    ),
    RateLimitCase("runs events", f"/api/runs/{RATE_LIMIT_RUN_ID}/events", "runs"),
    RateLimitCase("metrics list", "/api/metrics", "metrics"),
    RateLimitCase("metrics detail", "/api/metrics/od600", "metrics"),
    RateLimitCase("settings detail", "/api/settings/default_timezone", "settings"),
    RateLimitCase("settings list", "/api/settings", "settings"),
    RateLimitCase("settings timezone", "/api/settings/timezone/default", "settings"),
    RateLimitCase("docs schema", "/api/docs/schema", "docs_schema"),
    RateLimitCase("docs tables", "/api/docs/schema/tables", "docs_schema"),
    RateLimitCase("docs database", "/api/docs/database", "docs_database"),
    RateLimitCase("docs assets", "/api/docs/database/_static/app.css", "docs_assets"),
    RateLimitCase("ingestion list", "/api/runs/run-1/ingestions", "ingestion"),
    RateLimitCase("ingestion detail", "/api/ingestions/job-1", "ingestion"),
    RateLimitCase(
        "curation list",
        f"/api/runs/{CURATION_RUN_ID}/curation-actions",
        "curation",
    ),
]


EXPECTED_GET_ROUTE_PATHS = {
    "/api/data/{file_id}",
    "/api/runs",
    "/api/runs/{run_id}",
    "/api/runs/{run_id}/data",
    "/api/runs/{run_id}/events",
    "/api/metrics",
    "/api/metrics/{code}",
    "/api/settings/{key}",
    "/api/settings",
    "/api/settings/timezone/default",
    "/api/docs/schema",
    "/api/docs/schema/tables",
    "/api/docs/database",
    "/api/docs/database/",
    "/api/docs/database/{path:path}",
    "/api/runs/{run_id}/ingestions",
    "/api/ingestions/{job_id}",
    "/api/runs/{run_id}/curation-actions",
}


TARGET_GET_HANDLERS = [
    data.get_file_data,
    runs.list_runs,
    runs.get_run,
    runs.get_run_data,
    runs.get_run_events,
    metrics.list_metrics,
    metrics.get_metric,
    settings.get_setting,
    settings.list_settings,
    settings.get_default_timezone,
    docs.get_database_schema,
    docs.get_table_summary,
    docs.get_database_docs,
    docs.get_database_docs_assets,
    ingestion.list_run_ingestions,
    ingestion.get_ingestion_job,
    curation.list_run_curation_actions,
]


def _data_limit_burst() -> int:
    match = re.match(r"\s*(\d+)", DATA_LIMIT)
    assert match, f"Unable to parse DATA_LIMIT={DATA_LIMIT!r}"
    return int(match.group(1))


def _get_route(path: str) -> APIRoute:
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path == path and "GET" in route.methods:
            return route
    raise AssertionError(f"GET route not found for {path}")


@pytest.fixture(autouse=True)
def clear_dependency_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _enable_rate_limiter():
    """Re-enable the rate limiter for this module (disabled globally in conftest)."""
    limiter.enabled = True
    yield
    limiter.enabled = False


def test_all_target_get_handlers_accept_request_parameter():
    for handler in TARGET_GET_HANDLERS:
        assert "request" in inspect.signature(handler).parameters


def test_registered_get_routes_expose_request_to_fastapi():
    registered_paths = {
        route.path for route in app.routes if isinstance(route, APIRoute) and "GET" in route.methods
    }
    assert EXPECTED_GET_ROUTE_PATHS.issubset(registered_paths)

    for path in EXPECTED_GET_ROUTE_PATHS:
        route = _get_route(path)
        assert route.dependant.request_param_name == "request"


@pytest.mark.parametrize("case", RATE_LIMIT_CASES, ids=lambda case: case.name)
def test_get_routes_return_429_after_exceeding_data_limit(
    case: RateLimitCase,
    client,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    app.dependency_overrides[require_auth] = _principal

    setup_result = SETUPS[case.setup_name](monkeypatch, tmp_path)
    try:
        if isinstance(setup_result, FakeDB):
            app.dependency_overrides[get_db] = lambda db=setup_result: db
            app.dependency_overrides[get_scientific_db] = lambda db=setup_result: db

        headers = {"X-Forwarded-For": f"198.51.100.{RATE_LIMIT_CASES.index(case) + 1}"}

        success_response = None
        for _ in range(_data_limit_burst()):
            success_response = client.get(case.path, headers=headers)
            assert success_response.status_code == 200

        limited_response = client.get(case.path, headers=headers)

        assert success_response is not None
        assert limited_response.status_code == 429
    finally:
        if hasattr(setup_result, "dispose"):
            setup_result.dispose()
