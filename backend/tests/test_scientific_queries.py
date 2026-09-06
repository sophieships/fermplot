"""Typed scientific query parity, budgets, snapshot coherence and refusal contracts."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db import database as database_module
from app.db.database import get_scientific_db
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    Measurement,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    ScientificPreparationAdmission,
    Unit,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.api.endpoints import scientific_queries as query_endpoint
from app.services import scientific_queries as query_service
from app.services import series_queries
from app.schemas.scientific_queries import SERIES_MAX_POINT_BUDGET
from app.services.scientific_admission import (
    PREPARATION_CONCURRENT_LIMITS,
    admit_preparation,
    finish_preparation,
)
from app.services.run_data_revisions import bump_run_data_revisions
from tests.scientific_read_fixtures import establish_scientific_read_fixture

pytestmark = pytest.mark.integration

OBSERVATION_TABLES = (
    "measurements",
    "measurements_raw",
    "measurements_normalized",
    "assay_results",
)


class Fixture:
    """One seeded sandbox with runs, metrics and a client authorised as its scientist."""

    def __init__(self, client, engine, run_ids, metric_ids, experiment_id):
        self.client = client
        self.engine = engine
        self.run_ids = run_ids
        self.metric_ids = metric_ids
        self.experiment_id = experiment_id


def _seed_metrics(db, count):
    metrics = []
    for _index in range(count):
        tag = uuid4().hex[:12]
        unit = Unit(
            id=uuid4(),
            symbol=f"sq-{tag}",
            name=f"Synthetic query unit {tag}",
            unit_type="concentration",
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code=f"synthetic_query_metric_{tag}",
            name=f"Synthetic query metric {tag}",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        metrics.append(metric)
    db.flush()
    return metrics


def _seed_runs(db, experiment_id, metrics, *, count, points):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    runs = []
    for index in range(count):
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=experiment_id,
            name=f"Query run {index}",
            status="completed",
            origin_ts_utc=origin,
            origin_kind="declared",
            data_revision=0,
        )
        db.add(run)
        runs.append(run)
    db.flush()
    for run in runs:
        for metric in metrics:
            for point in range(points):
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        unit_id=metric.default_unit_id,
                        time_hours=float(point),
                        ts_utc=origin + timedelta(hours=point),
                        value_numeric=float(point + 1),
                        quality="good",
                    )
                )
    db.flush()
    establish_scientific_read_fixture(db, run_ids=[run.id for run in runs])
    return runs


@pytest.fixture
def queries(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"})
    )
    engine = create_engine(guarded_database.database_url)
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    with Session(engine) as db:
        seed_development(db)
        db.commit()
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/experiments",
                headers={"Idempotency-Key": str(uuid4())},
                json={"name": "Typed query study", "experiment_type": "optimization"},
            )
            assert created.status_code == 201, created.text
            experiment_id = UUID(created.json()["result"]["id"])
            with Session(engine) as db:
                metrics = _seed_metrics(db, 2)
                runs = _seed_runs(db, experiment_id, metrics, count=2, points=6)
                metric_ids = [metric.id for metric in metrics]
                run_ids = [run.id for run in runs]
                db.commit()
            yield Fixture(client, engine, run_ids, metric_ids, experiment_id)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _series_body(fixture, **overrides):
    return {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [str(run_id) for run_id in fixture.run_ids],
        "metric_ids": [str(metric_id) for metric_id in fixture.metric_ids],
        **overrides,
    }


def _compare_body(fixture, codes, **overrides):
    return {
        "series_representation": "acquisition-v1",
        "run_ids": [str(run_id) for run_id in fixture.run_ids],
        "metrics": codes,
        **overrides,
    }


def _metric_codes(fixture):
    with Session(fixture.engine) as db:
        return [
            db.get(MeasurementType, metric_id).code for metric_id in fixture.metric_ids
        ]


def test_series_query_and_legacy_comparison_agree_on_one_fixture(queries):
    codes = _metric_codes(queries)
    legacy = queries.client.post(
        "/api/runs/compare", json=_compare_body(queries, codes, max_points_per_series=1000)
    )
    typed = queries.client.post(
        "/api/scientific-queries", json=_series_body(queries, point_budget=1000)
    )
    assert legacy.status_code == 200, legacy.text
    assert typed.status_code == 200, typed.text
    legacy_body, typed_body = legacy.json(), typed.json()

    assert typed_body["catalog_fingerprint"] == legacy_body["catalog_fingerprint"]
    assert typed_body["input_revisions"] == legacy_body["input_revisions"]
    assert [item["run_id"] for item in typed_body["runs"]] == [
        str(run_id) for run_id in queries.run_ids
    ]
    assert all(item["view"]["frame"] == "run_relative" for item in typed_body["runs"])
    assert typed_body["point_budget"] == 1000
    assert typed_body["reduction_algorithm"] == "minmax"
    assert typed_body["discovered_series"] == len(legacy_body["series"]) == 4

    legacy_series = {item["series_id"]: item for item in legacy_body["series"]}
    typed_series = {item["series_id"]: item for item in typed_body["series"]}
    assert set(typed_series) == set(legacy_series)
    for series_id, typed_item in typed_series.items():
        legacy_item = legacy_series[series_id]
        assert typed_item["descriptor"] == legacy_item["descriptor"]
        assert typed_item["values"] == [point["value"] for point in legacy_item["points"]]
        assert typed_item["times"] == [point["time_hours"] for point in legacy_item["points"]]
        assert typed_item["qualities"] == [point["quality"] for point in legacy_item["points"]]
        assert typed_item["gap_after"] == legacy_item["gap_after"]
        assert typed_item["retained_point_count"] == legacy_item["point_count"]
        assert typed_item["original_point_count"] == legacy_item["original_point_count"]
        assert typed_item["excluded_point_count"] == 0
    assert typed_body["retained_point_count"] == sum(
        item["point_count"] for item in legacy_body["series"]
    )
    assert [
        (item["run_id"], item["variable_name"], item["reason"])
        for item in typed_body["missing_series"]
    ] == [
        (item["run_id"], item["variable_name"], item["reason"])
        for item in legacy_body["missing_series"]
    ]
    assert typed.headers["cache-control"] == "private, no-store"


def test_expected_revision_and_fingerprint_mismatch_keeps_the_legacy_refusal(queries):
    codes = _metric_codes(queries)
    current = queries.client.post("/api/runs/compare", json=_compare_body(queries, codes))
    assert current.status_code == 200, current.text
    fingerprint = current.json()["catalog_fingerprint"]
    expected = [
        {"run_id": str(run_id), "expected_data_revision": "0"} for run_id in queries.run_ids
    ]
    with Session(queries.engine) as db:
        bump_run_data_revisions(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[queries.run_ids[0]]
        )
        db.commit()

    stale = queries.client.post(
        "/api/runs/compare",
        json=_compare_body(
            queries, codes, expected_revisions=expected, expected_catalog_fingerprint=fingerprint
        ),
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "comparison_revision_mismatch"
    assert stale.json()["detail"]["current_revisions"] == [
        {"run_id": str(queries.run_ids[0]), "data_revision": "1"},
        {"run_id": str(queries.run_ids[1]), "data_revision": "0"},
    ]
    assert stale.headers["cache-control"] == "private, no-store"

    typed = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert typed.status_code == 200, typed.text
    assert typed.json()["input_revisions"] == [
        {"run_id": str(queries.run_ids[0]), "data_revision": "1"},
        {"run_id": str(queries.run_ids[1]), "data_revision": "0"},
    ]


def _foreign_run(engine):
    with Session(engine) as db:
        workspace = Workspace(id=uuid4(), slug=f"other-{uuid4().hex}", name="Other workspace")
        db.add(workspace)
        db.flush()
        run = Run(
            id=uuid4(), workspace_id=workspace.id, name="Foreign run", status="completed"
        )
        db.add(run)
        db.commit()
        return run.id


@pytest.mark.parametrize("path", ["/api/scientific-queries", "/api/scientific-queries/estimate"])
def test_hidden_and_mixed_workspace_ids_return_a_generic_404(queries, path):
    foreign_run_id = _foreign_run(queries.engine)
    mixed = queries.client.post(
        path,
        json=_series_body(
            queries, run_ids=[str(queries.run_ids[0]), str(foreign_run_id)]
        ),
    )
    assert mixed.status_code == 404
    assert mixed.json() == {"detail": {"code": "not_found"}}
    assert str(foreign_run_id) not in mixed.text
    assert mixed.headers["cache-control"] == "private, no-store"

    unknown_metric = queries.client.post(
        path, json=_series_body(queries, metric_ids=[str(uuid4())])
    )
    assert unknown_metric.status_code == 404
    assert unknown_metric.json() == {"detail": {"code": "metric_not_found"}}

    hidden_run_and_unknown_metric = queries.client.post(
        path,
        json=_series_body(
            queries, run_ids=[str(foreign_run_id)], metric_ids=[str(uuid4())]
        ),
    )
    assert hidden_run_and_unknown_metric.status_code == 404
    assert hidden_run_and_unknown_metric.json() == {"detail": {"code": "not_found"}}

    for kind in ("responses", "table"):
        unknown_study = queries.client.post(
            path, json={"kind": kind, "experiment_id": str(uuid4()), "limit": 500}
        )
        assert unknown_study.status_code == 404, unknown_study.text
        assert unknown_study.json() == {"detail": {"code": "not_found"}}


def test_discovered_series_boundary_refuses_the_whole_operation(queries):
    with Session(queries.engine) as db:
        metrics = _seed_metrics(db, 8)
        admitted = _seed_runs(db, queries.experiment_id, metrics, count=6, points=2)
        refused = _seed_runs(db, queries.experiment_id, metrics[:7], count=7, points=2)
        admitted_ids = [str(run.id) for run in admitted]
        refused_ids = [str(run.id) for run in refused]
        admitted_metrics = [str(metric.id) for metric in metrics]
        refused_metrics = [str(metric.id) for metric in metrics[:7]]
        db.commit()

    estimate = queries.client.post(
        "/api/scientific-queries/estimate",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": admitted_ids,
            "metric_ids": admitted_metrics,
        },
    )
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["series"]["discovered_series"] == 48
    assert estimate.json()["series"]["projected_retained_points"] == 96
    assert estimate.json()["admissible"] is True
    assert estimate.json()["limits"]["discovered_series"] == 48

    at_limit = queries.client.post(
        "/api/scientific-queries",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": admitted_ids,
            "metric_ids": admitted_metrics,
        },
    )
    assert at_limit.status_code == 200, at_limit.text
    assert at_limit.json()["discovered_series"] == 48
    assert len(at_limit.json()["series"]) == 48

    over_limit = queries.client.post(
        "/api/scientific-queries",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": refused_ids,
            "metric_ids": refused_metrics,
        },
    )
    assert over_limit.status_code == 422
    detail = over_limit.json()["detail"]
    assert detail["code"] == "scientific_query_refused"
    assert detail["refusals"] == [
        {"limit": "series_discovered", "requested": 49, "allowed": 48}
    ]

    over_estimate = queries.client.post(
        "/api/scientific-queries/estimate",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": refused_ids,
            "metric_ids": refused_metrics,
        },
    )
    assert over_estimate.status_code == 200, over_estimate.text
    assert over_estimate.json()["series"]["projected_retained_points"] is None
    assert over_estimate.json()["admissible"] is False
    assert over_estimate.json()["refusals"] == [
        {"limit": "series_discovered", "requested": 49, "allowed": 48}
    ]


def test_shape_ceilings_refuse_before_any_discovery_count(queries, monkeypatch):
    with Session(queries.engine) as db:
        visible = [
            Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name=f"Empty run {index}",
                status="completed",
            )
            for index in range(13)
        ]
        db.add_all(visible)
        nine_metrics = [str(metric.id) for metric in _seed_metrics(db, 9)]
        db.commit()
        visible_ids = [str(run.id) for run in visible]

    monkeypatch.setattr(
        query_service,
        "count_discovered_series",
        lambda *args, **kwargs: pytest.fail("An inadmissible shape must not count discovery"),
    )
    hidden = queries.client.post(
        "/api/scientific-queries",
        json=_series_body(queries, run_ids=[*visible_ids[:12], str(uuid4())]),
    )
    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}

    over_runs = queries.client.post(
        "/api/scientific-queries", json=_series_body(queries, run_ids=visible_ids)
    )
    assert over_runs.status_code == 422
    assert over_runs.json()["detail"]["refusals"] == [
        {"limit": "series_runs", "requested": 13, "allowed": 12}
    ]

    over_metrics = queries.client.post(
        "/api/scientific-queries", json=_series_body(queries, metric_ids=nine_metrics)
    )
    assert over_metrics.status_code == 422
    assert over_metrics.json()["detail"]["refusals"] == [
        {"limit": "series_metrics", "requested": 9, "allowed": 8}
    ]

    refused = queries.client.post(
        "/api/scientific-queries", json=_series_body(queries, point_budget=3)
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["refusals"] == [
        {"limit": "series_point_budget", "requested": 3, "allowed": 2000}
    ]


def test_payload_byte_boundary_refuses_the_whole_operation(queries, monkeypatch):
    admitted = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert admitted.status_code == 200, admitted.text
    size = len(admitted.content)

    monkeypatch.setattr(query_service, "PAYLOAD_BYTES", size)
    at_limit = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert at_limit.status_code == 200, at_limit.text

    monkeypatch.setattr(query_service, "PAYLOAD_BYTES", size - 1)
    over_limit = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert over_limit.status_code == 413
    refusal = over_limit.json()["detail"]["refusals"][0]
    assert refusal["limit"] == "payload_bytes"
    assert refusal["allowed"] == size - 1
    assert refusal["requested"] == size
    assert over_limit.headers["cache-control"] == "private, no-store"


def test_oversized_request_body_is_refused_before_field_validation(queries):
    padded = _series_body(queries, event_anchor="a" * (64 * 1024))
    refused = queries.client.post("/api/scientific-queries", json=padded)
    assert refused.status_code == 413
    assert refused.json()["detail"]["refusals"][0]["limit"] == "request_bytes"


class ObservationTrap:
    """Fail the statement that reads an observation table on the API's own engine."""

    def __init__(self, *, strict: bool = True):
        self.strict = strict
        self.statements: list[str] = []
        self.observation_statements: list[str] = []

    def __call__(self, _conn, _cursor, statement, *_args):
        lowered = statement.lower()
        if any(
            f"from {table}" in lowered or f"join {table}" in lowered
            for table in OBSERVATION_TABLES
        ):
            self.observation_statements.append(lowered)
            if self.strict:
                raise AssertionError(f"prepared read touched an observation table: {lowered}")
            return
        self.statements.append(lowered)

    def __enter__(self):
        event.listen(database_module.engine, "before_cursor_execute", self)
        return self

    def __exit__(self, *_exception):
        event.remove(database_module.engine, "before_cursor_execute", self)
        return False


def test_prepared_queries_never_scan_observations_and_cost_the_same_as_density_grows(queries):
    with ObservationTrap(strict=False) as control:
        series = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert series.status_code == 200, series.text
    assert control.observation_statements, (
        "the trap never saw the series query read an observation table on the API's engine, "
        "so it cannot prove the prepared reads avoided one"
    )

    for kind in ("responses", "table"):
        with ObservationTrap() as trap:
            first = queries.client.post(
                "/api/scientific-queries",
                json={"kind": kind, "experiment_id": str(queries.experiment_id)},
            )
        assert not trap.observation_statements
        assert first.status_code == 200, first.text
        statements = trap.statements
        baseline = len(statements)

        with Session(queries.engine) as db:
            metric_id = queries.metric_ids[0]
            unit_id = db.get(MeasurementType, metric_id).default_unit_id
            for point in range(200):
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=queries.run_ids[0],
                        measurement_type_id=metric_id,
                        measurement_type_version=1,
                        unit_id=unit_id,
                        time_hours=100.0 + point,
                        value_numeric=float(point),
                        quality="good",
                    )
                )
            db.commit()

        with ObservationTrap() as repeat:
            second = queries.client.post(
                "/api/scientific-queries",
                json={"kind": kind, "experiment_id": str(queries.experiment_id)},
            )
        assert not repeat.observation_statements
        assert second.status_code == 200, second.text
        assert len(repeat.statements) == baseline
        assert second.json() == first.json()


def test_display_point_budget_never_changes_a_prepared_table_value(queries):
    table = queries.client.post(
        "/api/scientific-queries",
        json={"kind": "table", "experiment_id": str(queries.experiment_id)},
    )
    assert table.status_code == 200, table.text
    before = table.json()["matrix"]

    originals = set()
    for budget in (4, 1000, 2000):
        series = queries.client.post(
            "/api/scientific-queries", json=_series_body(queries, point_budget=budget)
        )
        assert series.status_code == 200, series.text
        body = series.json()
        assert body["point_budget"] == budget
        originals.add(
            tuple(sorted(item["original_point_count"] for item in body["series"]))
        )
        assert all(
            item["retained_point_count"] <= budget
            and item["retained_point_count"] + item["excluded_point_count"]
            == item["original_point_count"]
            for item in body["series"]
        )
    assert len(originals) == 1

    after = queries.client.post(
        "/api/scientific-queries",
        json={"kind": "table", "experiment_id": str(queries.experiment_id)},
    )
    assert after.status_code == 200, after.text
    assert after.json()["matrix"] == before


def test_estimate_reports_counts_without_extracting_observations(queries, monkeypatch):
    monkeypatch.setattr(
        series_queries,
        "select_retained_measurements",
        lambda *args, **kwargs: pytest.fail("An estimate must not extract observations"),
    )
    estimate = queries.client.post(
        "/api/scientific-queries/estimate", json=_series_body(queries, point_budget=500)
    )
    assert estimate.status_code == 200, estimate.text
    body = estimate.json()
    assert body["admissible"] is True
    assert body["refusals"] == []
    assert body["series"]["discovered_series"] == 4
    assert body["series"]["eligible_observations"] == 24
    assert body["series"]["projected_retained_points"] == 24
    assert body["series"]["metrics"] == 2
    assert body["limits"] == {
        "request_bytes": 64 * 1024,
        "payload_bytes": 5 * 1024**2,
        "statement_timeout_ms": 5000,
        "transaction_timeout_ms": 10000,
        "lock_timeout_ms": 250,
        "runs": 12,
        "metrics": 8,
        "discovered_series": 48,
        "point_budget_range": [4, 2000],
        "retained_points": 48000,
        "eligible_observations": 1_000_000,
        "reference_runs": None,
        "responses": None,
        "page_limit": None,
    }
    assert estimate.headers["cache-control"] == "private, no-store"


def test_transaction_budget_deadline_refuses_the_typed_query(queries, monkeypatch):
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", 60)
    counted = query_service.count_discovered_series

    def sleep_past_the_statement_deadline(db, *args, **kwargs):
        db.execute(text("SELECT pg_sleep(0.5)"))
        return counted(db, *args, **kwargs)

    monkeypatch.setattr(
        query_service, "count_discovered_series", sleep_past_the_statement_deadline
    )
    refused = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert refused.status_code == 503
    assert refused.json() == {"detail": {"code": "scientific_read_unavailable"}}
    assert refused.headers["cache-control"] == "private, no-store"
    assert refused.headers["retry-after"] == "1"


def test_series_query_reads_data_definitions_and_overlays_in_one_snapshot(queries):
    body = _series_body(queries, include_events=True, include_phases=True)
    original = series_queries.select_retained_measurements
    published: dict = {}

    def publish_then_select(db, actor, **kwargs):
        if not published:
            with Session(queries.engine) as writer:
                run_id = queries.run_ids[0]
                metric_id = queries.metric_ids[0]
                writer.add_all(
                    [
                        RunEvent(
                            id=uuid4(), run_id=run_id, event_type="induction", time_source="manual"
                        ),
                        ProcessPhase(
                            id=uuid4(),
                            run_id=run_id,
                            phase_type="production",
                            start_time_hours=1,
                        ),
                        Measurement(
                            id=uuid4(),
                            workspace_id=DEVELOPMENT_SANDBOX_ID,
                            run_id=run_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            unit_id=writer.get(MeasurementType, metric_id).default_unit_id,
                            time_hours=99.0,
                            value_numeric=99.0,
                            quality="good",
                        ),
                    ]
                )
                writer.get(MeasurementType, metric_id).name = "Renamed after the snapshot"
                bump_run_data_revisions(
                    writer, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[run_id]
                )
                establish_scientific_read_fixture(writer, run_ids=[run_id])
                writer.commit()
            published["done"] = True
        return original(db, actor, **kwargs)

    before = queries.client.post("/api/scientific-queries", json=body)
    assert before.status_code == 200, before.text
    fingerprint = before.json()["catalog_fingerprint"]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(series_queries, "select_retained_measurements", publish_then_select)
        during = queries.client.post("/api/scientific-queries", json=body)
    assert during.status_code == 200, during.text
    snapshot = during.json()
    assert snapshot["catalog_fingerprint"] == fingerprint
    assert snapshot["input_revisions"] == [
        {"run_id": str(run_id), "data_revision": "0"} for run_id in queries.run_ids
    ]
    assert snapshot["events"] == {str(run_id): [] for run_id in queries.run_ids}
    assert snapshot["phases"] == {str(run_id): [] for run_id in queries.run_ids}
    assert all(99.0 not in item["values"] for item in snapshot["series"])

    after = queries.client.post("/api/scientific-queries", json=body)
    assert after.status_code == 200, after.text
    later = after.json()
    assert later["catalog_fingerprint"] != fingerprint
    assert later["input_revisions"][0] == {"run_id": str(queries.run_ids[0]), "data_revision": "1"}
    assert len(later["events"][str(queries.run_ids[0])]) == 1
    assert len(later["phases"][str(queries.run_ids[0])]) == 1


def test_prepared_queries_report_uncomputed_state_and_a_recompute_command(queries):
    with Session(queries.engine) as db:
        etag = queries.client.get(f"/api/experiments/{queries.experiment_id}").headers["ETag"]
        metric_id, unit_id = queries.metric_ids[0], db.get(
            MeasurementType, queries.metric_ids[0]
        ).default_unit_id
    authored = queries.client.put(
        f"/api/experiments/{queries.experiment_id}/responses",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
        json={
            "responses": [
                {
                    "label": "Peak concentration",
                    "position": 1,
                    "is_primary": True,
                    "spec": {
                        "input": {"metric_id": str(metric_id), "source_kind": "measurements"},
                        "calculation": {"method": "max:v1"},
                        "output": {"unit_id": str(unit_id)},
                    },
                }
            ]
        },
    )
    assert authored.status_code == 200, authored.text

    result = queries.client.post(
        "/api/scientific-queries",
        json={"kind": "responses", "experiment_id": str(queries.experiment_id)},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["kind"] == "responses"
    assert [cell["freshness"] for row in body["rows"] for cell in row["cells"]] == [
        "uncomputed",
        "uncomputed",
    ]
    assert all("unit" not in row for row in body["rows"])
    assert body["recompute"]["operation"] == "experiment.responses.recompute"
    assert body["recompute"]["required_role"] == "scientist"
    assert body["recompute"]["path"] == (
        f"/api/experiments/{queries.experiment_id}/responses/recompute"
    )
    assert sorted(body["recompute"]["run_ids"]) == sorted(
        str(run_id) for run_id in queries.run_ids
    )
    assert body["recompute"]["spec_version_ids"] == [
        body["responses"][0]["spec_version_id"]
    ]

    with Session(queries.engine) as db:
        jobs = db.scalar(select(text("count(*)")).select_from(text("response_jobs")))
    assert jobs == 0

    table = queries.client.post(
        "/api/scientific-queries",
        json={"kind": "table", "experiment_id": str(queries.experiment_id)},
    )
    assert table.status_code == 200, table.text
    assert "unit" in table.json()["matrix"]["rows"][0]
    assert table.json()["recompute"]["run_ids"] == body["recompute"]["run_ids"]


def _admissions(engine):
    with Session(engine) as db:
        return db.scalars(
            select(ScientificPreparationAdmission).order_by(
                ScientificPreparationAdmission.admitted_at
            )
        ).all()


def _hold_preparation_slots(engine, count):
    """Take slots through the shared helper any interactive preparation uses."""
    tokens = []
    with Session(engine) as db:
        for _ in range(count):
            tokens.append(
                admit_preparation(
                    db,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    principal_id=DEVELOPER_USER_ID,
                    ttl_seconds=60,
                ).token
            )
        db.commit()
    return tokens


def test_query_admission_refuses_at_the_shared_principal_limit(queries, monkeypatch):
    tokens = _hold_preparation_slots(queries.engine, PREPARATION_CONCURRENT_LIMITS["principal"])
    monkeypatch.setattr(
        database_module,
        "scientific_read_session",
        lambda bind: pytest.fail("A refused admission must not open a scientific snapshot"),
    )
    refused = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert refused.status_code == 429
    assert refused.json() == {
        "detail": {
            "code": "preparation_concurrency_exceeded",
            "scope": "principal",
            "limit": PREPARATION_CONCURRENT_LIMITS["principal"],
        }
    }
    assert refused.headers["cache-control"] == "private, no-store"
    assert [row.finished_at for row in _admissions(queries.engine)] == [None] * len(tokens)

    monkeypatch.undo()
    with Session(queries.engine) as db:
        assert finish_preparation(db, tokens[0]) is True
        db.commit()
    admitted = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert admitted.status_code == 200, admitted.text


def test_estimate_never_takes_a_preparation_slot(queries):
    _hold_preparation_slots(queries.engine, PREPARATION_CONCURRENT_LIMITS["principal"])
    estimate = queries.client.post(
        "/api/scientific-queries/estimate", json=_series_body(queries)
    )
    assert estimate.status_code == 200, estimate.text
    assert len(_admissions(queries.engine)) == PREPARATION_CONCURRENT_LIMITS["principal"]


def test_query_admission_slot_is_released_after_success_refusal_and_failure(queries, monkeypatch):
    admitted = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert admitted.status_code == 200, admitted.text
    refused = queries.client.post(
        "/api/scientific-queries", json=_series_body(queries, point_budget=3)
    )
    assert refused.status_code == 422

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic query failure")

    monkeypatch.setattr(query_endpoint, "run_query", fail)
    with pytest.raises(RuntimeError):
        queries.client.post("/api/scientific-queries", json=_series_body(queries))
    monkeypatch.undo()

    rows = _admissions(queries.engine)
    assert len(rows) == 3
    assert all(row.finished_at is not None for row in rows)
    assert all(row.principal_id == DEVELOPER_USER_ID for row in rows)
    assert all(row.workspace_id == DEVELOPMENT_SANDBOX_ID for row in rows)

    again = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert again.status_code == 200, again.text


def _snapshot_dependency_scopes(operation):
    routes = {
        f"{method} {route.path_format}": route
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    found, pending = [], list(routes[operation].dependant.dependencies)
    while pending:
        dependency = pending.pop()
        if dependency.call is get_scientific_db:
            found.append(dependency.scope)
        pending.extend(dependency.dependencies)
    return found


@pytest.mark.parametrize(
    "operation",
    [
        "POST /api/scientific-queries",
        "POST /api/scientific-queries/estimate",
        "POST /api/runs/compare",
        "GET /api/runs/{run_id}/data",
    ],
)
def test_scientific_snapshot_is_released_when_the_handler_returns(operation):
    assert _snapshot_dependency_scopes(operation) == ["function"]


def test_query_leaves_no_open_scientific_transaction(queries):
    observed: dict = {}
    original = query_service.run_query

    def record_backend(db, actor, query):
        observed["pid"] = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
        return original(db, actor, query)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(query_endpoint, "run_query", record_backend)
        answered = queries.client.post("/api/scientific-queries", json=_series_body(queries))
    assert answered.status_code == 200, answered.text
    with Session(queries.engine) as observer:
        assert observer.execute(
            text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"),
            {"pid": observed["pid"]},
        ).scalar_one()


def test_sparse_series_at_the_maximum_point_budget_are_admitted(queries):
    with Session(queries.engine) as db:
        metrics = _seed_metrics(db, 6)
        runs = _seed_runs(db, queries.experiment_id, metrics, count=5, points=2)
        run_ids = [str(run.id) for run in runs]
        metric_ids = [str(metric.id) for metric in metrics]
        db.commit()

    body = {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": run_ids,
        "metric_ids": metric_ids,
        "point_budget": SERIES_MAX_POINT_BUDGET,
    }
    estimate = queries.client.post("/api/scientific-queries/estimate", json=body)
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["series"]["discovered_series"] == 30
    assert estimate.json()["series"]["projected_retained_points"] == 60
    assert estimate.json()["admissible"] is True

    answered = queries.client.post("/api/scientific-queries", json=body)
    assert answered.status_code == 200, answered.text
    assert answered.json()["retained_point_count"] == 60


def test_retained_point_bound_follows_each_series_own_density(queries, monkeypatch):
    with Session(queries.engine) as db:
        metrics = _seed_metrics(db, 3)
        sparse = _seed_runs(db, queries.experiment_id, metrics[:2], count=1, points=2)
        dense = _seed_runs(db, queries.experiment_id, metrics[2:], count=1, points=100)
        run_ids = [str(run.id) for run in (*sparse, *dense)]
        metric_ids = [str(metric.id) for metric in metrics]
        db.commit()

    body = {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": run_ids,
        "metric_ids": metric_ids,
        "point_budget": 10,
    }
    estimate = queries.client.post("/api/scientific-queries/estimate", json=body)
    assert estimate.status_code == 200, estimate.text
    counts = estimate.json()["series"]
    assert counts["discovered_series"] == 3
    assert counts["eligible_observations"] == 104
    # One dense series capped at the budget plus two sparse ones, not 3 x 10 and not 104.
    assert counts["projected_retained_points"] == 14

    monkeypatch.setattr(query_service, "SERIES_RETAINED_POINT_LIMIT", 20)
    admitted = queries.client.post("/api/scientific-queries", json=body)
    assert admitted.status_code == 200, admitted.text
    assert admitted.json()["retained_point_count"] == 14

    monkeypatch.setattr(query_service, "SERIES_RETAINED_POINT_LIMIT", 13)
    refused = queries.client.post("/api/scientific-queries", json=body)
    assert refused.status_code == 422
    assert refused.json()["detail"]["refusals"] == [
        {"limit": "series_retained_points", "requested": 14, "allowed": 13}
    ]


def test_series_order_compares_metric_versions_as_numbers(queries):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Session(queries.engine) as db:
        [metric] = _seed_metrics(db, 1)
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name="Two-digit version run",
            status="completed",
            origin_ts_utc=origin,
            origin_kind="declared",
            data_revision=0,
        )
        db.add(run)
        db.flush()
        for version in (2, 10):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=version,
                    unit_id=metric.default_unit_id,
                    time_hours=float(version),
                    ts_utc=origin + timedelta(hours=version),
                    value_numeric=float(version),
                    quality="good",
                )
            )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        run_id, metric_id = str(run.id), str(metric.id)
        db.commit()

    detail = queries.client.get(
        f"/api/runs/{run_id}/data", params={"series_representation": "acquisition-v1"}
    )
    assert detail.status_code == 200, detail.text
    assert [
        variable["descriptor"]["metric_version"] for variable in detail.json()["variables"]
    ] == [2, 10]

    typed = queries.client.post(
        "/api/scientific-queries",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [run_id],
            "metric_ids": [metric_id],
        },
    )
    assert typed.status_code == 200, typed.text
    assert [item["descriptor"]["metric_version"] for item in typed.json()["series"]] == [2, 10]

    comparison = queries.client.post(
        "/api/runs/compare",
        json={"series_representation": "acquisition-v1", "run_ids": [run_id]},
    )
    assert comparison.status_code == 200, comparison.text
    assert [
        item["descriptor"]["metric_version"] for item in comparison.json()["series"]
    ] == [2, 10]
