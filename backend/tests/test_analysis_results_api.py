"""Tests for persisted analysis run APIs and service boundary."""

from datetime import datetime, timezone
from contextlib import contextmanager
import logging
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from app.api.endpoints import analysis
from app.models.domain import (
    AuditAction,
    AnalysisResult,
    AnalysisRun,
    DerivedMetric,
    Measurement,
    Run,
    TargetType,
    UploadedFile,
)
from app.schemas.analysis_results import AnalysisRunCreate, DerivedMetricRecomputeRequest
from app.schemas.auth import Principal
from app.services.analysis_results import AnalysisService
from app.services.audit_context import AuditContext
from app.services.derived_metrics import (
    DerivedMetricRead,
    DerivedMetricService,
    _advisory_lock_key,
    value_unit,
)


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
    )


def _request(path: str = "/api/analysis-runs") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


class FakeQuery:
    """Minimal chainable query object for analysis tests."""

    def __init__(self, items=None, first_item=None):
        self.items = list(items or [])
        self.first_item = first_item
        self._offset = 0
        self._limit = len(self.items)

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, offset):
        self._offset = offset
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def first(self):
        return self.first_item

    def count(self):
        return len(self.items)

    def all(self):
        return self.items[self._offset : self._offset + self._limit]


class FakeAnalysisDB:
    """DB double that supports endpoint reads and service persistence."""

    def __init__(
        self,
        file_record=None,
        run_record=None,
        analysis_runs=None,
        derived_metrics=None,
        measurements=None,
        query_sequence=None,
    ):
        self.file_record = file_record
        self.run_record = run_record
        self.analysis_runs = list(analysis_runs or [])
        self.derived_metrics = list(derived_metrics or [])
        self.measurements = list(measurements or [])
        self.query_sequence = list(query_sequence or [])
        self.added = []
        self.committed = False
        self.commit_count = 0
        self.rollback_count = 0
        self.savepoint_count = 0

    def query(self, *models):
        if self.query_sequence:
            return self.query_sequence.pop(0)
        if models == (UploadedFile,):
            return FakeQuery(first_item=self.file_record)
        if models == (AnalysisRun,):
            return FakeQuery(items=self.analysis_runs)
        if models == (DerivedMetric,):
            return FakeQuery(items=self.derived_metrics)
        if models == (Measurement,):
            return FakeQuery(items=self.measurements)
        return FakeQuery()

    def get(self, model, object_id):
        if model is AnalysisRun:
            return next((run for run in self.analysis_runs if run.id == object_id), None)
        if model is Run and self.run_record is not None and self.run_record.id == object_id:
            return self.run_record
        return None

    def add(self, value):
        self.added.append(value)
        if isinstance(value, AnalysisRun) and value not in self.analysis_runs:
            self.analysis_runs.append(value)
        if isinstance(value, DerivedMetric) and value not in self.derived_metrics:
            self.derived_metrics.append(value)

    def flush(self):
        now = datetime.now(timezone.utc)
        for value in self.added:
            if getattr(value, "created_at", None) is None:
                value.created_at = now

    def commit(self):
        self.committed = True
        self.commit_count += 1

    def rollback(self):
        self.committed = False
        self.rollback_count += 1

    @contextmanager
    def begin_nested(self):
        self.savepoint_count += 1
        added_count = len(self.added)
        derived_count = len(self.derived_metrics)
        try:
            yield
        except Exception:
            del self.added[added_count:]
            del self.derived_metrics[derived_count:]
            raise


def _metric(code, name, role, **overrides):
    return SimpleNamespace(
        id=uuid4(),
        code=code,
        name=name,
        analysis_role=role,
        method=overrides.get("method"),
        basis=overrides.get("basis"),
    )


def _measurement(metric, time_hours, value, quality="good", unit="g/L"):
    return SimpleNamespace(
        id=uuid4(),
        file_id=uuid4(),
        run_id=uuid4(),
        measurement_type_id=metric.id,
        quality=quality,
        time_hours=time_hours,
        value_numeric=value,
        measurement_metadata={"unit_symbol": unit},
    )


def _lineage_measurement(run_id, metric_id, value, quality="good"):
    return SimpleNamespace(
        id=uuid4(),
        run_id=run_id,
        measurement_type_id=metric_id,
        measurement_type_version=1,
        quality=quality,
        time_hours=1.0,
        value_numeric=value,
        value_text=None,
        value_json=None,
    )


def _derived_metric(run_id, **overrides):
    now = datetime.now(timezone.utc)
    metric = DerivedMetric(
        id=overrides.get("id", uuid4()),
        run_id=run_id,
        analysis_run_id=overrides.get("analysis_run_id", uuid4()),
        analysis_result_id=overrides.get("analysis_result_id", uuid4()),
        result_type=overrides.get("result_type", "growth_rate"),
        measurement_type_id=overrides.get("measurement_type_id", uuid4()),
        variable_code=overrides.get("variable_code", "biomass"),
        variable_display_name=overrides.get("variable_display_name", "Biomass"),
        method_version=overrides.get("method_version", "bioprocess-calculator:v2"),
        version=overrides.get("version", 1),
        lineage_hash=overrides.get("lineage_hash", "stored-hash"),
        value_numeric=overrides.get("value_numeric", 0.4),
        value_json=overrides.get("value_json", {"scalar_outputs": {"growth_rate": 0.4}}),
        quality_filter=overrides.get("quality_filter", ["good", "suspect"]),
        input_measurement_ids=overrides.get("input_measurement_ids", []),
        stale=overrides.get("stale", False),
        created_at=overrides.get("created_at", now),
        created_by=overrides.get("created_by", "tester"),
    )
    return metric


def test_analysis_service_persists_run_inputs_and_results():
    """Service should persist selected inputs and calculation outputs."""
    biomass = _metric("biomass", "Biomass", "biomass")
    product = _metric("product", "Product", "product")
    substrate = _metric("substrate", "Substrate", "substrate")
    peak = _metric("peak_metric", "Peak Metric", "peak")
    rows = [
        (_measurement(biomass, 0.0, 0.2), biomass),
        (_measurement(biomass, 1.0, 0.5), biomass),
        (_measurement(biomass, 2.0, 1.4), biomass),
        (_measurement(product, 0.0, 0.0), product),
        (_measurement(product, 2.0, 2.0), product),
        (_measurement(substrate, 0.0, 10.0), substrate),
        (_measurement(substrate, 2.0, 5.0), substrate),
        (_measurement(peak, 0.0, 1.0), peak),
        (_measurement(peak, 1.0, 5.0), peak),
        (_measurement(peak, 2.0, 1.0), peak),
    ]
    workspace_id = uuid4()
    file_record = SimpleNamespace(
        id=uuid4(),
        filename="analysis.csv",
        workspace_id=workspace_id,
    )
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[biomass]),
            FakeQuery(items=[product]),
            FakeQuery(items=[substrate]),
            FakeQuery(items=[peak]),
        ]
    )

    execution = AnalysisService().run_file_analysis(
        db,
        file_record=file_record,
        quality_filter=("good",),
        parameters={"window": "auto"},
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.legacy_response["analysis_run_id"] == str(execution.analysis_run.id)
    assert execution.analysis_run.method_version == "bioprocess-calculator:v2"
    assert execution.analysis_run.workspace_id == workspace_id
    assert execution.analysis_run.quality_filter == ["good"]
    assert execution.analysis_run.selected_variables["biomass"]["code"] == "biomass"
    # The seam: `value_unit` reads this snapshot, so assert against the one the service
    # actually wrote rather than a hand-written fixture. Rekeying `selected_variables` or
    # renaming its `unit` key would otherwise blank every composed unit silently.
    assert value_unit("yield", execution.analysis_run.selected_variables) == "g/L/(g/L)"
    assert value_unit("productivity", execution.analysis_run.selected_variables) == "g/L/h"
    assert {result.result_type for result in execution.analysis_run.results} >= {
        "growth_rate",
        "productivity",
        "yield",
        "peaks",
    }
    assert db.committed is True


def test_analysis_service_defaults_exclude_bad_quality_measurements():
    """Service should exclude bad-quality measurements unless explicitly requested."""
    biomass = _metric("biomass", "Biomass", "biomass")
    rows = [
        (_measurement(biomass, 0.0, 0.2), biomass),
        (_measurement(biomass, 1.0, 0.5), biomass),
        (_measurement(biomass, 2.0, 99.0, quality="bad"), biomass),
        (_measurement(biomass, 3.0, 1.4), biomass),
    ]
    file_record = SimpleNamespace(
        id=uuid4(),
        filename="analysis.csv",
        workspace_id=uuid4(),
    )
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[biomass]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
        ]
    )

    execution = AnalysisService().run_file_analysis(
        db,
        file_record=file_record,
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.analysis_run.quality_filter == ["good", "suspect"]
    assert set(execution.analysis_run.input_measurement_ids) == {
        str(rows[0][0].id),
        str(rows[1][0].id),
        str(rows[3][0].id),
    }


def test_analysis_service_stores_quality_filters_in_canonical_order():
    """Analysis runs should persist quality filters in stable vocabulary order."""
    biomass = _metric("biomass", "Biomass", "biomass")
    rows = [
        (_measurement(biomass, 0.0, 0.2, quality="good"), biomass),
        (_measurement(biomass, 1.0, 0.5, quality="suspect"), biomass),
        (_measurement(biomass, 2.0, 1.4, quality="bad"), biomass),
    ]
    file_record = SimpleNamespace(
        id=uuid4(),
        filename="analysis.csv",
        workspace_id=uuid4(),
    )
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[biomass]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
        ]
    )

    execution = AnalysisService().run_file_analysis(
        db,
        file_record=file_record,
        quality_filter=("suspect", "good"),
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.analysis_run.quality_filter == ["good", "suspect"]


def test_analysis_service_records_structured_warnings():
    """Service should persist structured warnings for unsafe analysis context."""
    product = _metric(
        "product",
        "Product",
        "product",
        method="hplc",
        basis="wet_weight",
    )
    substrate = _metric(
        "substrate",
        "Substrate",
        "substrate",
        method="enzymatic",
        basis="dry_weight",
    )
    rows = [
        (_measurement(product, 0.0, 0.0, quality="suspect", unit="g/L"), product),
        (_measurement(product, 2.0, 2.0, unit="g/L"), product),
        (_measurement(substrate, 0.0, 10.0, unit="mM"), substrate),
        (_measurement(substrate, 2.0, 5.0, unit="mM"), substrate),
    ]
    file_record = SimpleNamespace(
        id=uuid4(),
        filename="analysis.csv",
        workspace_id=uuid4(),
    )
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[]),
            FakeQuery(items=[product]),
            FakeQuery(items=[substrate]),
            FakeQuery(items=[]),
        ]
    )

    execution = AnalysisService().run_file_analysis(
        db,
        file_record=file_record,
        quality_filter=("good", "suspect"),
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    warning_codes = {warning["code"] for warning in execution.analysis_run.warnings}
    assert {
        "unit_mismatch",
        "basis_mismatch",
        "method_mismatch",
        "missing_role",
        "missing_context",
        "low_quality_data",
    }.issubset(warning_codes)


def test_nonpositive_substrate_consumption_materializes_null_yield_with_warning():
    """A degenerate yield should be warning-labelled and never materialize as zero."""
    product = _metric("product", "Product", "product", basis="mass")
    substrate = _metric("substrate", "Substrate", "substrate", basis="mass")
    run_id = uuid4()
    rows = [
        (_measurement(product, 0.0, 0.0), product),
        (_measurement(product, 2.0, 2.0), product),
        (_measurement(substrate, 0.0, 10.0), substrate),
        (_measurement(substrate, 2.0, 10.0), substrate),
    ]
    for measurement, _ in rows:
        measurement.run_id = run_id
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[]),
            FakeQuery(items=[product]),
            FakeQuery(items=[substrate]),
            FakeQuery(items=[]),
        ]
    )

    execution = AnalysisService().run_run_analysis(
        db,
        run_record=SimpleNamespace(id=run_id, workspace_id=uuid4()),
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )
    metrics = DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=execution.analysis_run,
        lineage_hash="current-hash",
    )
    yield_metric = next(metric for metric in metrics if metric.result_type == "yield")

    assert yield_metric.value_numeric is None
    assert yield_metric.value_json["scalar_outputs"]["yield"] is None
    assert yield_metric.value_json["warnings"] == [
        {
            "code": "non_positive_substrate_consumption",
            "message": "Yield requires positive substrate consumption.",
            "detail": {
                "result_type": "yield",
                "error": "Substrate consumption must be positive",
            },
        }
    ]


def test_mixed_product_units_warn_and_leave_derived_metrics_unlabelled():
    """Every metric consuming a mixed-unit role should warn and omit its unit label."""
    product = _metric("product", "Product", "product", basis="mass")
    substrate = _metric("substrate", "Substrate", "substrate", basis="mass")
    run_id = uuid4()
    rows = [
        (_measurement(product, 0.0, 0.0, unit="g/L"), product),
        (_measurement(product, 2.0, 2_000.0, unit="mg/L"), product),
        (_measurement(substrate, 0.0, 10.0, unit="g/L"), substrate),
        (_measurement(substrate, 2.0, 5.0, unit="g/L"), substrate),
    ]
    for measurement, _ in rows:
        measurement.run_id = run_id
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[]),
            FakeQuery(items=[product]),
            FakeQuery(items=[substrate]),
            FakeQuery(items=[]),
        ]
    )

    execution = AnalysisService().run_run_analysis(
        db,
        run_record=SimpleNamespace(id=run_id, workspace_id=uuid4()),
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )
    metrics = DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=execution.analysis_run,
        lineage_hash="current-hash",
    )
    metrics_by_type = {metric.result_type: metric for metric in metrics}

    assert execution.analysis_run.selected_variables["product"]["unit"] is None
    assert value_unit("yield", execution.analysis_run.selected_variables) is None
    assert value_unit("productivity", execution.analysis_run.selected_variables) is None
    for result_type in ("yield", "productivity"):
        assert any(
            warning["code"] == "unit_mismatch"
            and warning["detail"]["role"] == "product"
            and warning["detail"]["units"] == ["g/L", "mg/L"]
            for warning in metrics_by_type[result_type].value_json["warnings"]
        )


def test_analysis_service_can_run_against_run_input():
    """Service should support run-centric analysis inputs."""
    biomass = _metric("biomass", "Biomass", "biomass")
    run_id = uuid4()
    rows = [
        (_measurement(biomass, 0.0, 0.2), biomass),
        (_measurement(biomass, 1.0, 0.5), biomass),
        (_measurement(biomass, 2.0, 1.4), biomass),
    ]
    for measurement, _ in rows:
        measurement.run_id = run_id
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=rows),
            FakeQuery(items=[biomass]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
            FakeQuery(items=[]),
        ]
    )

    workspace_id = uuid4()
    execution = AnalysisService().run_run_analysis(
        db,
        run_record=SimpleNamespace(id=run_id, workspace_id=workspace_id),
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.analysis_run.run_id == run_id
    assert execution.analysis_run.workspace_id == workspace_id
    assert execution.analysis_run.uploaded_file_id is None
    assert execution.analysis_run.input_query["source"] == "run"
    assert execution.legacy_response["run_id"] == str(run_id)


def test_derived_metric_service_materializes_append_only_versions():
    """Derived service should append versions from persisted analysis results."""
    run_id = uuid4()
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1", "m2"],
        quality_filter=["good"],
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        measurement_type_id=uuid4(),
        variable_code="biomass",
        variable_display_name="Biomass",
        scalar_outputs={"growth_rate": 0.42, "doubling_time": 1.65},
        warnings=[],
    )
    analysis_run.results.append(result)
    existing = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        version=1,
    )
    db = FakeAnalysisDB(derived_metrics=[existing])

    metrics = DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    assert len(metrics) == 1
    assert metrics[0].version == 2
    assert metrics[0].value_numeric == 0.42
    assert metrics[0].value_json["scalar_outputs"]["doubling_time"] == 1.65
    assert metrics[0].lineage_hash == "current-hash"
    assert db.committed is True


def test_derived_metric_service_retries_version_collision():
    """Derived materialization should recover when another writer claims a version."""
    run_id = uuid4()
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good"],
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        measurement_type_id=uuid4(),
        variable_code="biomass",
        variable_display_name="Biomass",
        scalar_outputs={"growth_rate": 0.42},
        warnings=[],
    )
    analysis_run.results.append(result)

    class CollisionDB(FakeAnalysisDB):
        def __init__(self):
            super().__init__(
                derived_metrics=[
                    _derived_metric(
                        run_id,
                        result_type="growth_rate",
                        variable_code="biomass",
                        version=1,
                    )
                ]
            )
            self.fail_once = True

        def flush(self):
            super().flush()
            if self.fail_once:
                self.fail_once = False
                raise IntegrityError("insert", {}, Exception("duplicate version"))

    metrics = DerivedMetricService().materialize_analysis_run(
        CollisionDB(),
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    assert metrics[0].version == 3


def _single_result_analysis_run(run_id):
    """Build an analysis run with one growth-rate result for concurrency tests."""
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good"],
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        measurement_type_id=uuid4(),
        variable_code="biomass",
        variable_display_name="Biomass",
        scalar_outputs={"growth_rate": 0.42},
        warnings=[],
    )
    analysis_run.results.append(result)
    return analysis_run


def _multi_result_analysis_run(run_id, result_specs):
    """Build an analysis run with one result per (result_type, variable_code)."""
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good"],
        created_by="tester",
    )
    for result_type, variable_code in result_specs:
        analysis_run.results.append(
            AnalysisResult(
                id=uuid4(),
                analysis_run_id=analysis_run.id,
                result_type=result_type,
                measurement_type_id=uuid4(),
                variable_code=variable_code,
                variable_display_name=variable_code.title(),
                scalar_outputs={result_type: 0.42},
                warnings=[],
            )
        )
    return analysis_run


def test_advisory_lock_key_is_deterministic_unique_and_in_bigint_range():
    """Lock keys must be stable per input, differ across inputs, and fit bigint."""
    parts = ("run-1", "growth_rate", "biomass", "bioprocess-calculator:v2")
    key = _advisory_lock_key(*parts)

    assert _advisory_lock_key(*parts) == key
    assert _advisory_lock_key("run-1", "yield", "biomass", "bioprocess-calculator:v2") != key
    assert _advisory_lock_key("run-2", "growth_rate", "biomass", "bioprocess-calculator:v2") != key
    # pg_advisory_xact_lock requires a signed 64-bit (bigint) key.
    assert -(2**63) <= key < 2**63


def test_advisory_lock_key_distinguishes_ambiguous_delimiter_inputs():
    """Length-prefixed parts must not collide when a part contains the delimiter."""
    # A plain "|" join would map both of these to "a|b|c".
    assert _advisory_lock_key("a|b", "c") != _advisory_lock_key("a", "b|c")


def test_derived_metric_rollback_removes_staged_rows_before_retry():
    """Rollback must clear staged rows so the retry re-derives the next version."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    class RollbackTrackingDB(FakeAnalysisDB):
        """DB double whose rollback actually unstages rows added this attempt."""

        def __init__(self):
            super().__init__(
                derived_metrics=[
                    _derived_metric(
                        run_id,
                        result_type="growth_rate",
                        variable_code="biomass",
                        version=1,
                    )
                ]
            )
            self.fail_once = True
            self.versions_seen = []
            self._staged_this_attempt = []
            self.rollbacks = 0

        def add(self, value):
            super().add(value)
            if isinstance(value, DerivedMetric):
                self._staged_this_attempt.append(value)
                self.versions_seen.append(value.version)

        def flush(self):
            super().flush()
            if self.fail_once:
                self.fail_once = False
                raise IntegrityError("insert", {}, Exception("duplicate version"))

        def rollback(self):
            super().rollback()
            self.rollbacks += 1
            for staged in self._staged_this_attempt:
                if staged in self.derived_metrics:
                    self.derived_metrics.remove(staged)
                if staged in self.added:
                    self.added.remove(staged)
            self._staged_this_attempt = []

    db = RollbackTrackingDB()
    metrics = DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    assert db.rollbacks == 1
    # First attempt stages v2, rollback unstages it, retry re-derives v2 again.
    assert db.versions_seen == [2, 2]
    assert [metric.version for metric in metrics] == [2]
    assert db.committed is True


class _PostgresEventDB(FakeAnalysisDB):
    """Postgres-dialect double recording lock executes and version reads in order."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.events = []

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement, params=None):
        self.events.append(("execute", str(statement), params))
        return None

    def query(self, *models):
        if models == (DerivedMetric,):
            self.events.append(("query", None, None))
        return super().query(*models)


def test_derived_metric_acquires_advisory_lock_before_version_read():
    """PostgreSQL writes must lock the version key before reading the max version."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)
    db = _PostgresEventDB()

    DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    lock_events = [event for event in db.events if event[0] == "execute"]
    assert len(lock_events) == 1
    _, statement, params = lock_events[0]
    assert "pg_advisory_xact_lock" in statement
    assert set(params) == {"lock_key"}
    assert isinstance(params["lock_key"], int)
    # Lock must precede the version read to make allocation race-safe.
    assert db.events[0][0] == "execute"
    assert ("query", None, None) in db.events
    assert db.events.index(("execute", statement, params)) < db.events.index(("query", None, None))


def test_derived_metric_locks_each_result_key_distinctly_on_postgres():
    """Each result must take its own advisory lock with a distinct key."""
    run_id = uuid4()
    analysis_run = _multi_result_analysis_run(
        run_id,
        [("growth_rate", "biomass"), ("yield", "product"), ("productivity", "product")],
    )
    db = _PostgresEventDB()

    DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    lock_keys = [params["lock_key"] for kind, _, params in db.events if kind == "execute"]
    assert len(lock_keys) == 3
    assert len(set(lock_keys)) == 3


def test_derived_metric_skips_advisory_lock_off_postgres():
    """Non-PostgreSQL binds must not attempt the advisory-lock statement."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    executed = []

    class SqliteDB(FakeAnalysisDB):
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

        def execute(self, statement, params=None):
            executed.append((str(statement), params))
            return None

    DerivedMetricService().materialize_analysis_run(
        SqliteDB(),
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    assert executed == []


def test_derived_metric_reraises_after_repeated_version_collision():
    """A second collision must surface IntegrityError rather than retry forever."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    class AlwaysCollidingDB(FakeAnalysisDB):
        def __init__(self):
            super().__init__()
            self.flush_attempts = 0
            self.rollbacks = 0

        def flush(self):
            super().flush()
            self.flush_attempts += 1
            raise IntegrityError("insert", {}, Exception("duplicate version"))

        def rollback(self):
            super().rollback()
            self.rollbacks += 1

    db = AlwaysCollidingDB()
    with pytest.raises(IntegrityError):
        DerivedMetricService().materialize_analysis_run(
            db,
            analysis_run=analysis_run,
            lineage_hash="current-hash",
        )

    assert db.flush_attempts == 2
    assert db.rollbacks == 2
    assert db.committed is False


def test_derived_metric_logs_recovered_version_collision(caplog):
    """A collision recovered on retry must leave an observable log record."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    class CollisionDB(FakeAnalysisDB):
        def __init__(self):
            super().__init__(
                derived_metrics=[
                    _derived_metric(
                        run_id,
                        result_type="growth_rate",
                        variable_code="biomass",
                        version=1,
                    )
                ]
            )
            self.fail_once = True

        def flush(self):
            super().flush()
            if self.fail_once:
                self.fail_once = False
                raise IntegrityError("insert", {}, Exception("duplicate version"))

    with caplog.at_level(logging.INFO, logger="app.services.derived_metrics"):
        DerivedMetricService().materialize_analysis_run(
            CollisionDB(),
            analysis_run=analysis_run,
            lineage_hash="current-hash",
        )

    records = [
        record
        for record in caplog.records
        if "Recovered derived-metric version collision" in record.message
    ]
    assert len(records) == 1
    assert records[0].run_id == str(run_id)
    assert records[0].analysis_run_id == str(analysis_run.id)
    assert records[0].attempt == 2


def test_derived_metric_does_not_log_collision_on_clean_run(caplog):
    """A first-attempt success must not emit the collision-recovery log record."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    with caplog.at_level(logging.INFO, logger="app.services.derived_metrics"):
        DerivedMetricService().materialize_analysis_run(
            FakeAnalysisDB(),
            analysis_run=analysis_run,
            lineage_hash="current-hash",
        )

    assert not [
        record
        for record in caplog.records
        if "Recovered derived-metric version collision" in record.message
    ]


class RollbacklessDB:
    """Minimal DB double that lacks the Session rollback() protocol member."""

    def __init__(self):
        self.added = []
        self.flush_attempts = 0

    def query(self, *models):
        return FakeQuery()

    def add(self, value):
        self.added.append(value)

    def flush(self):
        self.flush_attempts += 1
        raise IntegrityError("insert", {}, Exception("duplicate version"))


def test_derived_metric_rollback_guard_rejects_non_session_db():
    """A db without rollback() must fail loudly rather than skip rollback silently."""
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    db = RollbacklessDB()
    assert not hasattr(db, "rollback")
    with pytest.raises(TypeError, match="RollbacklessDB"):
        DerivedMetricService().materialize_analysis_run(
            db,
            analysis_run=analysis_run,
            lineage_hash="current-hash",
        )
    # Guard must abort on the first collision, not silently retry on a dirty session.
    assert db.flush_attempts == 1


def test_derived_metric_recompute_logs_materialization(monkeypatch):
    """Recompute should audit created derived metric artifacts."""
    run_id = uuid4()
    workspace_id = uuid4()
    run_record = SimpleNamespace(id=run_id, workspace_id=workspace_id)
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        workspace_id=workspace_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good", "suspect"],
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        measurement_type_id=uuid4(),
        variable_code="biomass",
        variable_display_name="Biomass",
        scalar_outputs={"growth_rate": 0.42},
        warnings=[],
    )
    analysis_run.results.append(result)

    class FakeAnalysisService:
        def run_run_analysis(self, *args, **kwargs):
            return SimpleNamespace(analysis_run=analysis_run)

    calls = []
    db = FakeAnalysisDB(
        measurements=[_lineage_measurement(run_id, result.measurement_type_id, 1.0)]
    )

    def capture_log_event(*args, **kwargs):
        assert db.commit_count == 0
        calls.append(kwargs)
        return True

    monkeypatch.setattr("app.services.derived_metrics.log_event", capture_log_event)

    recompute = DerivedMetricService(analysis_service=FakeAnalysisService()).recompute_run(
        db,
        run_record=run_record,
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert len(recompute.metrics) == 1
    assert recompute.analysis_run.workspace_id == workspace_id
    assert calls[0]["action"] == AuditAction.CREATE
    assert calls[0]["target_type"] == TargetType.DERIVED_METRIC
    assert calls[0]["target_id"] == str(analysis_run.id)
    assert calls[0]["after"]["run_id"] == str(run_id)
    assert calls[0]["after"]["analysis_run_id"] == str(analysis_run.id)
    assert calls[0]["after"]["derived_metric_ids"] == [str(recompute.metrics[0].id)]
    assert calls[0]["after"]["quality_filter"] == ["good", "suspect"]
    assert calls[0]["after"]["count"] == 1
    assert db.commit_count == 1


def test_recompute_collision_preserves_staged_analysis_transaction(monkeypatch):
    """A materialization retry should roll back only its savepoint."""
    run_id = uuid4()
    workspace_id = uuid4()
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        workspace_id=workspace_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good"],
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        measurement_type_id=uuid4(),
        variable_code="biomass",
        scalar_outputs={"growth_rate": 0.42},
        warnings=[],
    )
    analysis_run.results.append(result)

    class StagingAnalysisService:
        def run_run_analysis(self, db, **kwargs):
            db.add(analysis_run)
            db.add(result)
            db.flush()
            return SimpleNamespace(analysis_run=analysis_run)

    class FirstMaterializationCollisionDB(FakeAnalysisDB):
        def __init__(self):
            super().__init__(
                measurements=[
                    _lineage_measurement(
                        run_id,
                        result.measurement_type_id,
                        1.0,
                    )
                ]
            )
            self.flush_count = 0

        def flush(self):
            self.flush_count += 1
            super().flush()
            if self.flush_count == 2:
                raise IntegrityError(
                    "insert",
                    {},
                    Exception("duplicate derived metric version"),
                )

    monkeypatch.setattr("app.services.derived_metrics.log_event", lambda *args, **kwargs: True)
    db = FirstMaterializationCollisionDB()

    recompute = DerivedMetricService(
        analysis_service=StagingAnalysisService()
    ).recompute_run(
        db,
        run_record=SimpleNamespace(id=run_id, workspace_id=workspace_id),
        quality_filter=("good",),
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert recompute.analysis_run is analysis_run
    assert analysis_run in db.analysis_runs
    assert result in db.added
    assert len(recompute.metrics) == 1
    assert db.savepoint_count == 2
    assert db.rollback_count == 0
    assert db.commit_count == 1


def test_derived_metric_service_marks_latest_rows_stale():
    """Latest reads should compare stored lineage to current curated inputs."""
    run_id = uuid4()
    metric_id = uuid4()
    measurement = _lineage_measurement(run_id, metric_id, 1.0)
    current_hash = DerivedMetricService().current_lineage_hash(
        FakeAnalysisDB(measurements=[measurement]),
        run_id=run_id,
    )
    stale_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        lineage_hash="old-hash",
        version=1,
    )
    fresh_metric = _derived_metric(
        run_id,
        result_type="yield",
        variable_code="product",
        lineage_hash=current_hash,
        version=1,
    )
    db = FakeAnalysisDB(
        derived_metrics=[stale_metric, fresh_metric],
        measurements=[measurement],
    )

    reads = DerivedMetricService().latest_for_run(db, run_id=run_id)

    stale_by_type = {read.metric.result_type: read.stale for read in reads}
    assert stale_by_type == {"growth_rate": True, "yield": False}
    assert {read.current_lineage_hash for read in reads} == {current_hash}
    assert {read.requested_quality_filter for read in reads} == {("good", "suspect")}
    assert {read.computed_quality_filter for read in reads} == {("good", "suspect")}


def test_derived_metric_latest_uses_default_recompute_filter():
    """Omitted derived-metric quality should match recompute's good,suspect default."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [
        _lineage_measurement(run_id, metric_id, 1.0, quality="good"),
        _lineage_measurement(run_id, metric_id, 2.0, quality="suspect"),
        _lineage_measurement(run_id, metric_id, 999.0, quality="bad"),
    ]
    current_hash = DerivedMetricService().current_lineage_hash(
        FakeAnalysisDB(measurements=measurements),
        run_id=run_id,
    )
    metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        lineage_hash=current_hash,
        quality_filter=["good", "suspect"],
    )

    reads = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(derived_metrics=[metric], measurements=measurements),
        run_id=run_id,
        quality_filter=None,
    )

    assert len(reads) == 1
    assert reads[0].stale is False
    assert reads[0].requested_quality_filter == ("good", "suspect")


def test_derived_metric_latest_filters_to_requested_quality():
    """Latest reads should not present metrics computed with another quality filter."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0, quality="good")]
    default_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        version=2,
        quality_filter=["good", "suspect"],
    )
    good_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        version=1,
        quality_filter=["good"],
    )

    reads = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(
            derived_metrics=[default_metric, good_metric],
            measurements=measurements,
        ),
        run_id=run_id,
        quality_filter=("good",),
    )

    assert [read.metric for read in reads] == [good_metric]
    assert reads[0].requested_quality_filter == ("good",)
    assert reads[0].computed_quality_filter == ("good",)


def test_derived_metric_latest_returns_empty_for_missing_quality_filter():
    """Reads should not mark a metric stale just because the requested filter differs."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0, quality="good")]
    default_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        quality_filter=["good", "suspect"],
    )

    reads = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(
            derived_metrics=[default_metric],
            measurements=measurements,
        ),
        run_id=run_id,
        quality_filter=("good",),
    )

    assert reads == []


def test_derived_metric_latest_hides_legacy_null_quality_filter_rows():
    """Legacy NULL-quality-filter rows stay hidden from every filtered read.

    Documents the v0.2 contract (issue #350): a derived metric written before
    quality_filter was recorded has computed_quality_filter == None, which never
    equals a requested filter, so it is excluded from default and explicit reads
    alike rather than surfacing under an unrelated filter.
    """
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0, quality="good")]
    legacy_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        quality_filter=None,
    )

    service = DerivedMetricService()

    default_reads = service.latest_for_run(
        FakeAnalysisDB(derived_metrics=[legacy_metric], measurements=measurements),
        run_id=run_id,
    )
    good_reads = service.latest_for_run(
        FakeAnalysisDB(derived_metrics=[legacy_metric], measurements=measurements),
        run_id=run_id,
        quality_filter=("good",),
    )

    assert default_reads == []
    assert good_reads == []


def _unit_analysis_run(run_id, selected_variables):
    return AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        quality_filter=["good", "suspect"],
        selected_variables=selected_variables,
        warnings=[],
        status="completed",
        created_at=datetime.now(timezone.utc),
    )


def test_value_unit_labels_the_computed_value_not_the_source_variable():
    """Composed units should describe the metric, not the series it was derived from."""
    selected_variables = {
        "biomass": {"code": "od_600", "display_name": "OD 600", "unit": "g/L"},
        "product": {"code": "product", "display_name": "Product", "unit": "g/L"},
        "substrate": {"code": "glucose", "display_name": "Glucose", "unit": "g/L"},
    }

    # A growth rate is a per-hour slope whatever the biomass unit is.
    assert value_unit("growth_rate", selected_variables) == "1/h"
    assert value_unit("growth_rate", None) == "1/h"
    assert value_unit("productivity", selected_variables) == "g/L/h"
    # Parenthesised so the ratio does not read as g/L divided by g and multiplied by L.
    assert value_unit("yield", selected_variables) == "g/L/(g/L)"
    # Series-only, and PeakMethod records no selected variable to name a unit from.
    assert value_unit("peaks", selected_variables) is None


def test_value_unit_returns_none_when_a_role_unit_is_missing():
    """A composed unit needs every role it names; a partial label would be wrong."""
    assert value_unit("yield", {"product": {"unit": "g"}}) is None
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": None}}) is None
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": "  "}}) is None
    assert value_unit("productivity", {}) is None
    # Unlike growth_rate, the composed types do read the snapshot, so a null one reaches
    # the guard rather than short-circuiting on the result type.
    assert value_unit("productivity", None) is None
    assert value_unit("yield", None) is None
    # A role present with a non-object snapshot is damage, not a variable without a unit.
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": "not-a-mapping"}) is None
    assert value_unit("productivity", {"product": {"unit": "g"}}) == "g/h"
    # Simple denominators stay bare.
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": "g"}}) == "g/g"


def test_derived_metric_latest_labels_units_from_the_parent_analysis_run():
    """Latest reads should carry a unit resolved from the run that produced each row."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0)]
    analysis_run = _unit_analysis_run(
        run_id,
        {
            "product": {"code": "product", "display_name": "Product", "unit": "g/L"},
            "substrate": {"code": "glucose", "display_name": "Glucose", "unit": "g/L"},
        },
    )
    growth = _derived_metric(
        run_id,
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        variable_code="biomass",
    )
    yield_metric = _derived_metric(
        run_id,
        analysis_run_id=analysis_run.id,
        result_type="yield",
        variable_code="product",
    )
    orphaned = _derived_metric(
        run_id,
        analysis_run_id=None,
        result_type="yield",
        variable_code="acetate",
    )

    reads = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(
            derived_metrics=[growth, yield_metric, orphaned],
            analysis_runs=[analysis_run],
            measurements=measurements,
        ),
        run_id=run_id,
    )

    units = {read.metric.variable_code: read.unit for read in reads}
    assert units == {"biomass": "1/h", "product": "g/L/(g/L)", "acetate": None}


class CountingGetDB(FakeAnalysisDB):
    """FakeAnalysisDB that records every primary-key fetch."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.get_calls = []

    def get(self, model, object_id):
        self.get_calls.append((model, object_id))
        return super().get(model, object_id)


def test_derived_metric_latest_resolves_each_analysis_run_once():
    """Rows sharing an analysis run must not each pay for their own parent fetch."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0)]
    analysis_run = _unit_analysis_run(run_id, {"product": {"unit": "g/L"}})
    metrics = [
        _derived_metric(
            run_id,
            analysis_run_id=analysis_run.id,
            result_type=result_type,
            variable_code="product",
        )
        for result_type in ("productivity", "yield")
    ]
    db = CountingGetDB(
        derived_metrics=metrics,
        analysis_runs=[analysis_run],
        measurements=measurements,
    )

    DerivedMetricService().latest_for_run(db, run_id=run_id)

    assert db.get_calls == [(AnalysisRun, analysis_run.id)]


def test_derived_metric_latest_degrades_when_the_parent_run_cannot_label_it(caplog):
    """Both a missing parent run and a NULL snapshot degrade, and both are reported."""
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0)]
    empty_run = _unit_analysis_run(run_id, None)
    missing_run_id = uuid4()
    unlabelled = _derived_metric(
        run_id,
        analysis_run_id=empty_run.id,
        result_type="productivity",
        variable_code="product",
    )
    dangling = _derived_metric(
        run_id,
        analysis_run_id=missing_run_id,
        result_type="yield",
        variable_code="product",
    )

    with caplog.at_level(logging.WARNING, logger="app.services.derived_metrics"):
        reads = DerivedMetricService().latest_for_run(
            FakeAnalysisDB(
                derived_metrics=[unlabelled, dangling],
                analysis_runs=[empty_run],
                measurements=measurements,
            ),
            run_id=run_id,
        )

    assert {read.metric.result_type: read.unit for read in reads} == {
        "productivity": None,
        "yield": None,
    }
    # Neither state is reachable: the FK cannot dangle, and `AnalysisService._persist`
    # always stores an object. Both are reported rather than absorbed as "no unit".
    messages = [record.message for record in caplog.records]
    assert sum("missing analysis run" in message for message in messages) == 1
    assert sum("recorded no selected_variables" in message for message in messages) == 1


@pytest.mark.asyncio
async def test_create_analysis_run_returns_persisted_results(monkeypatch):
    """Create endpoint should return persisted analysis run details."""
    file_record = SimpleNamespace(id=uuid4(), filename="analysis.csv")
    now = datetime.now(timezone.utc)
    analysis_run = AnalysisRun(
        id=uuid4(),
        uploaded_file_id=file_record.id,
        analysis_type="growth_yield_peak",
        method_version="bioprocess-calculator:v1",
        parameters={},
        input_query={"file_id": str(file_record.id)},
        input_measurement_ids=[],
        quality_filter=["good"],
        selected_variables={"biomass": {"code": "biomass"}},
        warnings=[],
        status="completed",
        created_at=now,
        created_by="tester",
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="growth_rate",
        scalar_outputs={"growth_rate": 0.4},
        warnings=[],
        created_at=now,
    )
    analysis_run.results.append(result)
    db = FakeAnalysisDB(file_record=file_record, analysis_runs=[analysis_run])
    monkeypatch.setattr(
        analysis.analysis_service,
        "run_file_analysis",
        lambda *args, **kwargs: SimpleNamespace(analysis_run=analysis_run),
    )

    response = await analysis.create_analysis_run(
        request=_request(),
        payload=AnalysisRunCreate(file_id=file_record.id, quality="good"),
        actor=_principal(),
        db=db,
    )

    assert response.id == analysis_run.id
    assert response.results[0].result_type == "growth_rate"


@pytest.mark.asyncio
async def test_create_analysis_run_accepts_run_input(monkeypatch):
    """Create endpoint should support run-centric analysis requests."""
    run_record = SimpleNamespace(id=uuid4())
    now = datetime.now(timezone.utc)
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_record.id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        parameters={},
        input_query={"run_id": str(run_record.id), "source": "run"},
        input_measurement_ids=[],
        quality_filter=["good", "suspect"],
        selected_variables={},
        warnings=[],
        status="completed",
        created_at=now,
        created_by="tester",
    )
    db = FakeAnalysisDB(run_record=run_record, analysis_runs=[analysis_run])
    monkeypatch.setattr(
        analysis.analysis_service,
        "run_run_analysis",
        lambda *args, **kwargs: SimpleNamespace(analysis_run=analysis_run),
    )

    response = await analysis.create_analysis_run(
        request=_request(),
        payload=AnalysisRunCreate(run_id=run_record.id),
        actor=_principal(),
        db=db,
    )

    assert response.run_id == run_record.id
    assert response.input_query == {"run_id": str(run_record.id), "source": "run"}


@pytest.mark.asyncio
async def test_get_analysis_run_returns_nested_results():
    """Get endpoint should return a persisted run with nested results."""
    now = datetime.now(timezone.utc)
    analysis_run = AnalysisRun(
        id=uuid4(),
        analysis_type="growth_yield_peak",
        method_version="bioprocess-calculator:v1",
        status="completed",
        created_at=now,
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="yield",
        scalar_outputs={"yield": 0.8},
        warnings=[],
        created_at=now,
    )
    analysis_run.results.append(result)
    db = FakeAnalysisDB(analysis_runs=[analysis_run])

    response = await analysis.get_analysis_run(
        request=_request(f"/api/analysis-runs/{analysis_run.id}"),
        analysis_run_id=analysis_run.id,
        actor=_principal(),
        db=db,
    )

    assert response.id == analysis_run.id
    assert response.results[0].scalar_outputs == {"yield": 0.8}


@pytest.mark.asyncio
async def test_list_run_derived_metrics_returns_freshness(monkeypatch):
    """Derived metric list endpoint should surface latest freshness state."""
    run_record = SimpleNamespace(id=uuid4())
    metric = _derived_metric(run_record.id, lineage_hash="stored-hash")
    db = FakeAnalysisDB(run_record=run_record)
    monkeypatch.setattr(
        analysis.derived_metric_service,
        "latest_for_run",
        lambda *args, **kwargs: [
            DerivedMetricRead(
                metric=metric,
                stale=True,
                current_lineage_hash="current-hash",
                requested_quality_filter=("good", "suspect"),
                computed_quality_filter=("good", "suspect"),
                unit=None,
            )
        ],
    )

    response = await analysis.list_run_derived_metrics(
        request=_request(f"/api/runs/{run_record.id}/derived-metrics"),
        run_id=run_record.id,
        quality=None,
        actor=_principal(),
        db=db,
    )

    assert response.run_id == run_record.id
    assert response.current_lineage_hash == "current-hash"
    assert response.requested_quality_filter == ["good", "suspect"]
    assert response.metrics[0].stale is True
    assert response.metrics[0].lineage_hash == "stored-hash"
    assert response.metrics[0].computed_quality_filter == ["good", "suspect"]


@pytest.mark.asyncio
async def test_list_run_derived_metrics_returns_unit_and_row_warnings(monkeypatch):
    """Each row should carry its own unit and the warnings its computation recorded."""
    run_record = SimpleNamespace(id=uuid4())
    warning = {"code": "unit_mismatch", "message": "Yield inputs disagree.", "detail": {}}
    labelled = _derived_metric(
        run_record.id,
        result_type="yield",
        value_json={"scalar_outputs": {"yield": 0.8}, "warnings": [warning]},
    )
    unlabelled = _derived_metric(
        run_record.id,
        result_type="peaks",
        value_numeric=None,
        value_json={"series_outputs": {"peak_times": [1.0]}, "warnings": []},
    )
    failed = _derived_metric(
        run_record.id,
        result_type="growth_rate",
        value_numeric=None,
        value_json={"scalar_outputs": {"error": "Insufficient data points"}, "warnings": []},
    )
    db = FakeAnalysisDB(run_record=run_record)
    monkeypatch.setattr(
        analysis.derived_metric_service,
        "latest_for_run",
        lambda *args, **kwargs: [
            DerivedMetricRead(
                metric=labelled,
                stale=False,
                current_lineage_hash="current-hash",
                requested_quality_filter=("good", "suspect"),
                computed_quality_filter=("good", "suspect"),
                unit="g/L/(g/L)",
            ),
            DerivedMetricRead(
                metric=unlabelled,
                stale=False,
                current_lineage_hash="current-hash",
                requested_quality_filter=("good", "suspect"),
                computed_quality_filter=("good", "suspect"),
                unit=None,
            ),
            DerivedMetricRead(
                metric=failed,
                stale=False,
                current_lineage_hash="current-hash",
                requested_quality_filter=("good", "suspect"),
                computed_quality_filter=("good", "suspect"),
                unit="1/h",
            ),
        ],
    )

    response = await analysis.list_run_derived_metrics(
        request=_request(f"/api/runs/{run_record.id}/derived-metrics"),
        run_id=run_record.id,
        quality=None,
        actor=_principal(),
        db=db,
    )

    assert response.metrics[0].unit == "g/L/(g/L)"
    assert response.metrics[0].value_json["warnings"] == [warning]
    assert response.metrics[1].unit is None
    assert response.metrics[1].value_json["warnings"] == []
    # A growth rate is `1/h` by construction even when the calculation produced no number;
    # the response must not label a null value, which reads as "dimensionless".
    assert response.metrics[2].value_numeric is None
    assert response.metrics[2].unit is None


@pytest.mark.asyncio
async def test_recompute_run_derived_metrics_labels_units_from_its_own_run(monkeypatch):
    """Recompute should label rows from the analysis run it just produced."""
    run_record = SimpleNamespace(id=uuid4())
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_record.id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=[],
        quality_filter=["good", "suspect"],
        selected_variables={"product": {"code": "product", "unit": "g/L"}},
        warnings=[],
        status="completed",
        created_at=datetime.now(timezone.utc),
        created_by="tester",
    )
    metric = _derived_metric(
        run_record.id,
        analysis_run_id=analysis_run.id,
        result_type="productivity",
        variable_code="product",
    )
    db = FakeAnalysisDB(run_record=run_record)
    monkeypatch.setattr(
        analysis.derived_metric_service,
        "recompute_run",
        lambda *args, **kwargs: SimpleNamespace(
            analysis_run=analysis_run,
            metrics=[metric],
            current_lineage_hash="current-hash",
            requested_quality_filter=("good", "suspect"),
        ),
    )

    response = await analysis.recompute_run_derived_metrics(
        request=_request(f"/api/runs/{run_record.id}/derived-metrics/recompute"),
        run_id=run_record.id,
        payload=DerivedMetricRecomputeRequest(),
        actor=_principal(),
        db=db,
    )

    assert response.metrics[0].unit == "g/L/h"


@pytest.mark.asyncio
async def test_recompute_run_derived_metrics_returns_created_versions(monkeypatch):
    """Recompute endpoint should delegate to derived service and return new rows."""
    run_record = SimpleNamespace(id=uuid4())
    analysis_run = AnalysisRun(
        id=uuid4(),
        run_id=run_record.id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=[],
        quality_filter=["good", "suspect"],
        selected_variables={},
        warnings=[],
        status="completed",
        created_at=datetime.now(timezone.utc),
        created_by="tester",
    )
    metric = _derived_metric(
        run_record.id,
        analysis_run_id=analysis_run.id,
        lineage_hash="current-hash",
        version=3,
    )
    db = FakeAnalysisDB(run_record=run_record)
    monkeypatch.setattr(
        analysis.derived_metric_service,
        "recompute_run",
        lambda *args, **kwargs: SimpleNamespace(
            analysis_run=analysis_run,
            metrics=[metric],
            current_lineage_hash="current-hash",
            requested_quality_filter=("good", "suspect"),
        ),
    )

    response = await analysis.recompute_run_derived_metrics(
        request=_request(f"/api/runs/{run_record.id}/derived-metrics/recompute"),
        run_id=run_record.id,
        payload=DerivedMetricRecomputeRequest(),
        actor=_principal(),
        db=db,
    )

    assert response.analysis_run.id == analysis_run.id
    assert response.current_lineage_hash == "current-hash"
    assert response.requested_quality_filter == ["good", "suspect"]
    assert response.metrics[0].version == 3
    assert response.metrics[0].stale is False


class FilteringQuery(FakeQuery):
    """FakeQuery that applies comparison criteria against its in-memory items."""

    def filter(self, *criteria):
        for criterion in criteria:
            self.items = [
                item
                for item in self.items
                if criterion.operator(
                    getattr(item, criterion.left.key), criterion.right.value
                )
            ]
        return self


def _listed_analysis_run(run_id, uploaded_file_id=None) -> AnalysisRun:
    return AnalysisRun(
        id=uuid4(),
        run_id=run_id,
        uploaded_file_id=uploaded_file_id,
        analysis_type="growth_yield_productivity_peak",
        method_version="bioprocess-calculator:v2",
        input_measurement_ids=["m1"],
        quality_filter=["good"],
        status="completed",
        created_at=datetime(2026, 8, 16, tzinfo=timezone.utc),
        created_by="tester",
    )


async def _list_analysis_runs(items, run_id, file_id=None):
    return await analysis.list_analysis_runs(
        request=_request("/api/analysis-runs"),
        file_id=file_id,
        run_id=run_id,
        limit=50,
        offset=0,
        actor=_principal(),
        db=FakeAnalysisDB(query_sequence=[FilteringQuery(items=items)]),
    )


@pytest.mark.asyncio
async def test_list_analysis_runs_filters_by_run_id():
    target_run_id = uuid4()
    target = _listed_analysis_run(target_run_id)
    other = _listed_analysis_run(uuid4())

    response = await _list_analysis_runs([target, other], target_run_id)

    assert response.total == 1
    assert [item.id for item in response.analysis_runs] == [target.id]
    assert response.has_more is False


@pytest.mark.asyncio
async def test_list_analysis_runs_returns_empty_list_for_unknown_run_id():
    existing = _listed_analysis_run(uuid4())

    response = await _list_analysis_runs([existing], uuid4())

    assert response.total == 0
    assert response.analysis_runs == []
    assert response.has_more is False


@pytest.mark.asyncio
async def test_list_analysis_runs_narrows_by_file_and_run_together():
    file_id = uuid4()
    run_id = uuid4()
    matching = _listed_analysis_run(run_id, uploaded_file_id=file_id)
    same_file_other_run = _listed_analysis_run(uuid4(), uploaded_file_id=file_id)
    items = [matching, same_file_other_run]

    both = await _list_analysis_runs(items, run_id, file_id=file_id)
    mismatched = await _list_analysis_runs(items, uuid4(), file_id=file_id)

    # The filters narrow together; a second `elif` branch would ignore one.
    assert [item.id for item in both.analysis_runs] == [matching.id]
    assert mismatched.analysis_runs == []
