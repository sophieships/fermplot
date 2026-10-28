"""Tests for persisted analysis run APIs and service boundary."""

from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
import logging
from types import MappingProxyType, SimpleNamespace
from uuid import UUID, uuid4

import numpy as np
import pytest
from sqlalchemy.exc import IntegrityError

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
from app.services.analysis_results import AnalysisService
from app.services.audit_context import AuditContext
from app.services.derived_metrics import (
    DerivedMetricLatest,
    DerivedMetricRead,
    DerivedMetricService,
    _advisory_lock_key,
    value_unit,
)
from tests.db_doubles import FakeQuery


class FakeExecuteResult:
    """Result double: iterates measurement rows; no catalogue mapping and no active plan."""

    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)

    def mappings(self):
        return SimpleNamespace(all=lambda: [])

    def scalar_one_or_none(self):
        return None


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
            return FakeQuery(first=self.file_record)
        if models == (Run,):
            return FakeQuery(first=self.run_record)
        if models == (AnalysisRun,):
            return FakeQuery(items=self.analysis_runs)
        if models == (DerivedMetric,):
            return FakeQuery(items=self.derived_metrics)
        if models == (Measurement,):
            return FakeQuery(items=self.measurements)
        return FakeQuery()

    def execute(self, *_args, **_kwargs):
        return FakeExecuteResult(self.measurements)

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
        acquisition_id=metric.id,
        measurement_type_id=metric.id,
        quality=quality,
        time_hours=time_hours,
        value_numeric=value,
        measurement_metadata={"unit_symbol": unit},
    )


def _eligible(rows):
    return [(measurement, metric, None) for measurement, metric in rows]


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
            FakeQuery(items=[biomass, product, substrate, peak]),
            FakeQuery(items=_eligible(rows)),
        ]
    )

    execution = AnalysisService().run_file_analysis(
        db,
        file_record=file_record,
        quality_filter=("good",),
        parameters={"window": "auto"},
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.analysis_run.method_version == "bioprocess-calculator:v2"
    assert execution.analysis_run.workspace_id == workspace_id
    assert execution.analysis_run.quality_filter == ["good"]
    assert execution.analysis_run.selected_variables["biomass"]["code"] == "biomass"
    # `value_unit` reads this snapshot; assert against the one the service wrote, not a
    # hand-written fixture.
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
            FakeQuery(items=[biomass]),
            FakeQuery(items=_eligible(rows)),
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
            FakeQuery(items=[biomass]),
            FakeQuery(items=_eligible(rows)),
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
            FakeQuery(items=[product, substrate]),
            FakeQuery(items=_eligible(rows)),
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
            FakeQuery(items=[product, substrate]),
            FakeQuery(items=_eligible(rows)),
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


@pytest.mark.parametrize(
    ("product_points", "substrate_points"),
    [
        (
            [(0.0, 0.0), (24.0, 5.0), (48.0, 10.0)],
            [(float(hour), 40.0 - 40.0 * hour / 48) for hour in range(49)],
        ),
        (
            [(float(hour), 10.0 * hour / 48) for hour in range(49)],
            [(0.0, 40.0), (48.0, 0.0)],
        ),
    ],
    ids=["substrate-sampled-more-often", "product-sampled-more-often"],
)
def test_yield_pairs_each_series_with_its_own_sample_times(product_points, substrate_points):
    product = _metric("product", "Product", "product", basis="mass")
    substrate = _metric("substrate", "Substrate", "substrate", basis="mass")
    run_id = uuid4()
    rows = [(_measurement(product, time, value), product) for time, value in product_points] + [
        (_measurement(substrate, time, value), substrate) for time, value in substrate_points
    ]
    for measurement, _ in rows:
        measurement.run_id = run_id
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=[product, substrate]),
            FakeQuery(items=_eligible(rows)),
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

    assert yield_metric.value_numeric == 0.25
    assert yield_metric.value_json["scalar_outputs"]["substrate_consumed"] == 40.0
    assert yield_metric.value_json["scalar_outputs"]["product_formed"] == 10.0


def test_mixed_product_units_warn_and_leave_derived_metrics_unlabelled():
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
            FakeQuery(items=[product, substrate]),
            FakeQuery(items=_eligible(rows)),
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
            FakeQuery(items=[biomass]),
            FakeQuery(items=_eligible(rows)),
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


def test_derived_metric_service_materializes_append_only_versions():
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
    parts = ("run-1", "growth_rate", "biomass", "bioprocess-calculator:v2")
    key = _advisory_lock_key(*parts)

    assert _advisory_lock_key(*parts) == key
    assert _advisory_lock_key("run-1", "yield", "biomass", "bioprocess-calculator:v2") != key
    assert _advisory_lock_key("run-2", "growth_rate", "biomass", "bioprocess-calculator:v2") != key
    # pg_advisory_xact_lock requires a signed 64-bit (bigint) key.
    assert -(2**63) <= key < 2**63


def test_advisory_lock_key_distinguishes_ambiguous_delimiter_inputs():
    # A plain "|" join would map both of these to "a|b|c".
    assert _advisory_lock_key("a|b", "c") != _advisory_lock_key("a", "b|c")


def test_derived_metric_rollback_removes_staged_rows_before_retry():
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
    assert db.versions_seen == [2, 2]
    assert [metric.version for metric in metrics] == [2]
    assert db.committed is True


class _PostgresEventDB(FakeAnalysisDB):
    """Postgres-dialect double recording the advisory lock executes."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.events = []

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement, params=None):
        self.events.append(("execute", str(statement), params))
        return None


def test_derived_metric_locks_each_result_key_distinctly_on_postgres():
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
    run_id = uuid4()
    analysis_run = _single_result_analysis_run(run_id)

    db = RollbacklessDB()
    with pytest.raises(TypeError, match="RollbacklessDB"):
        DerivedMetricService().materialize_analysis_run(
            db,
            analysis_run=analysis_run,
            lineage_hash="current-hash",
        )
    # Guard must abort on the first collision, not silently retry on a dirty session.
    assert db.flush_attempts == 1


def test_derived_metric_recompute_logs_materialization(monkeypatch):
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
        def metrics_by_role(self, db):
            return {}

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
        def metrics_by_role(self, db):
            return {}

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

    recompute = DerivedMetricService(analysis_service=StagingAnalysisService()).recompute_run(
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

    reads = DerivedMetricService().latest_for_run(db, run_id=run_id).metrics

    stale_by_type = {read.metric.result_type: read.stale for read in reads}
    assert stale_by_type == {"growth_rate": True, "yield": False}
    assert {read.current_lineage_hash for read in reads} == {current_hash}
    assert {read.requested_quality_filter for read in reads} == {("good", "suspect")}
    assert {read.computed_quality_filter for read in reads} == {("good", "suspect")}


def test_derived_metric_latest_uses_default_recompute_filter():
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

    reads = (
        DerivedMetricService()
        .latest_for_run(
            FakeAnalysisDB(derived_metrics=[metric], measurements=measurements),
            run_id=run_id,
            quality_filter=None,
        )
        .metrics
    )

    assert len(reads) == 1
    assert reads[0].stale is False
    assert reads[0].requested_quality_filter == ("good", "suspect")


def test_derived_metric_latest_filters_to_requested_quality():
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

    reads = (
        DerivedMetricService()
        .latest_for_run(
            FakeAnalysisDB(
                derived_metrics=[default_metric, good_metric],
                measurements=measurements,
            ),
            run_id=run_id,
            quality_filter=("good",),
        )
        .metrics
    )

    assert [read.metric for read in reads] == [good_metric]
    assert reads[0].requested_quality_filter == ("good",)
    assert reads[0].computed_quality_filter == ("good",)


def test_derived_metric_latest_returns_empty_for_missing_quality_filter():
    run_id = uuid4()
    metric_id = uuid4()
    measurements = [_lineage_measurement(run_id, metric_id, 1.0, quality="good")]
    default_metric = _derived_metric(
        run_id,
        result_type="growth_rate",
        variable_code="biomass",
        quality_filter=["good", "suspect"],
    )

    reads = (
        DerivedMetricService()
        .latest_for_run(
            FakeAnalysisDB(
                derived_metrics=[default_metric],
                measurements=measurements,
            ),
            run_id=run_id,
            quality_filter=("good",),
        )
        .metrics
    )

    assert reads == []


def test_derived_metric_latest_hides_legacy_null_quality_filter_rows():
    """Legacy rows with computed_quality_filter None never equal a requested filter (#350)."""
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
    ).metrics
    good_reads = service.latest_for_run(
        FakeAnalysisDB(derived_metrics=[legacy_metric], measurements=measurements),
        run_id=run_id,
        quality_filter=("good",),
    ).metrics

    assert default_reads == []
    assert good_reads == []


def test_derived_metric_latest_lists_computed_filters_newest_first():
    run_id = uuid4()
    measurements = [_lineage_measurement(run_id, uuid4(), 1.0, quality="good")]
    tied_at = datetime(2026, 10, 15, 9, 0, tzinfo=timezone.utc)
    rows = [
        _derived_metric(
            run_id,
            quality_filter=["suspect", "good"],
            created_at=datetime(2026, 10, 14, 9, 0, tzinfo=timezone.utc),
        ),
        _derived_metric(run_id, quality_filter=["good"], created_at=tied_at),
        _derived_metric(run_id, quality_filter=["bad"], created_at=tied_at),
        _derived_metric(
            run_id,
            quality_filter=["good", "suspect"],
            created_at=datetime(2026, 10, 13, 9, 0, tzinfo=timezone.utc),
        ),
        _derived_metric(
            run_id,
            quality_filter=None,
            created_at=datetime(2026, 10, 16, 9, 0, tzinfo=timezone.utc),
        ),
    ]

    latest = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(derived_metrics=rows, measurements=measurements),
        run_id=run_id,
        quality_filter=("suspect",),
    )

    assert latest.metrics == []
    assert latest.computed_quality_filters == [("bad",), ("good",), ("good", "suspect")]


def test_derived_metric_latest_lists_no_filters_for_a_run_without_metrics():
    run_id = uuid4()
    measurements = [_lineage_measurement(run_id, uuid4(), 1.0, quality="good")]

    latest = DerivedMetricService().latest_for_run(
        FakeAnalysisDB(measurements=measurements),
        run_id=run_id,
    )

    assert latest.computed_quality_filters == []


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
    selected_variables = {
        "biomass": {"code": "od_600", "display_name": "OD 600", "unit": "g/L"},
        "product": {"code": "product", "display_name": "Product", "unit": "g/L"},
        "substrate": {"code": "glucose", "display_name": "Glucose", "unit": "g/L"},
    }

    assert value_unit("growth_rate", selected_variables) == "1/h"
    assert value_unit("growth_rate", None) == "1/h"
    assert value_unit("productivity", selected_variables) == "g/L/h"
    # Parenthesised so the ratio does not read as g/L divided by g and multiplied by L.
    assert value_unit("yield", selected_variables) == "g/L/(g/L)"
    assert value_unit("peaks", selected_variables) is None


def test_value_unit_returns_none_when_a_role_unit_is_missing():
    assert value_unit("yield", {"product": {"unit": "g"}}) is None
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": None}}) is None
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": "  "}}) is None
    assert value_unit("productivity", {}) is None
    assert value_unit("productivity", None) is None
    assert value_unit("yield", None) is None
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": "not-a-mapping"}) is None
    assert value_unit("productivity", {"product": {"unit": "g"}}) == "g/h"
    assert value_unit("yield", {"product": {"unit": "g"}, "substrate": {"unit": "g"}}) == "g/g"


def test_derived_metric_latest_labels_units_from_the_parent_analysis_run():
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

    reads = (
        DerivedMetricService()
        .latest_for_run(
            FakeAnalysisDB(
                derived_metrics=[growth, yield_metric, orphaned],
                analysis_runs=[analysis_run],
                measurements=measurements,
            ),
            run_id=run_id,
        )
        .metrics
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

    DerivedMetricService().latest_for_run(db, run_id=run_id).metrics

    assert db.get_calls == [(AnalysisRun, analysis_run.id)]


def test_derived_metric_latest_degrades_when_the_parent_run_cannot_label_it(caplog):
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
        reads = (
            DerivedMetricService()
            .latest_for_run(
                FakeAnalysisDB(
                    derived_metrics=[unlabelled, dangling],
                    analysis_runs=[empty_run],
                    measurements=measurements,
                ),
                run_id=run_id,
            )
            .metrics
        )

    assert {read.metric.result_type: read.unit for read in reads} == {
        "productivity": None,
        "yield": None,
    }
    messages = [record.message for record in caplog.records]
    assert sum("missing analysis run" in message for message in messages) == 1
    assert sum("recorded no selected_variables" in message for message in messages) == 1


def test_create_analysis_run_returns_persisted_results(
    monkeypatch, principal_factory, http_request
):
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

    response = analysis.create_analysis_run(
        request=http_request("POST", "/api/analysis-runs"),
        payload=AnalysisRunCreate(file_id=file_record.id, quality="good"),
        actor=principal_factory("scientist"),
        db=db,
    )

    assert response.id == analysis_run.id
    assert response.results[0].result_type == "growth_rate"


def test_create_analysis_run_accepts_run_input(monkeypatch, principal_factory, http_request):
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

    response = analysis.create_analysis_run(
        request=http_request("POST", "/api/analysis-runs"),
        payload=AnalysisRunCreate(run_id=run_record.id),
        actor=principal_factory("scientist"),
        db=db,
    )

    assert response.run_id == run_record.id
    assert response.input_query == {"run_id": str(run_record.id), "source": "run"}


def test_get_analysis_run_returns_nested_results(principal_factory, http_request):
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

    response = analysis.get_analysis_run(
        request=http_request("POST", f"/api/analysis-runs/{analysis_run.id}"),
        analysis_run_id=analysis_run.id,
        actor=principal_factory("viewer"),
        db=db,
    )

    assert response.id == analysis_run.id
    assert response.results[0].scalar_outputs == {"yield": 0.8}


def test_list_run_derived_metrics_returns_freshness(monkeypatch, principal_factory, http_request):
    run_record = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
    metric = _derived_metric(run_record.id, lineage_hash="stored-hash")
    db = FakeAnalysisDB(run_record=run_record)
    monkeypatch.setattr(
        analysis.derived_metric_service,
        "latest_for_run",
        lambda *args, **kwargs: DerivedMetricLatest(
            current_lineage_hash="current-hash",
            computed_quality_filters=[("good",), ("good", "suspect")],
            metrics=[
                DerivedMetricRead(
                    metric=metric,
                    stale=True,
                    current_lineage_hash="current-hash",
                    requested_quality_filter=("good", "suspect"),
                    computed_quality_filter=("good", "suspect"),
                    unit=None,
                )
            ],
        ),
    )

    response = analysis.list_run_derived_metrics(
        request=http_request("POST", f"/api/runs/{run_record.id}/derived-metrics"),
        run_id=run_record.id,
        quality=None,
        actor=principal_factory("viewer"),
        db=db,
    )

    assert response.run_id == run_record.id
    assert response.current_lineage_hash == "current-hash"
    assert response.requested_quality_filter == ["good", "suspect"]
    assert response.metrics[0].stale is True
    assert response.metrics[0].lineage_hash == "stored-hash"
    assert response.metrics[0].computed_quality_filter == ["good", "suspect"]


def test_list_run_derived_metrics_returns_unit_and_row_warnings(
    monkeypatch, principal_factory, http_request
):
    run_record = SimpleNamespace(id=uuid4(), workspace_id=uuid4())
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
        lambda *args, **kwargs: DerivedMetricLatest(
            current_lineage_hash="current-hash",
            computed_quality_filters=[("good",), ("good", "suspect")],
            metrics=[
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
        ),
    )

    response = analysis.list_run_derived_metrics(
        request=http_request("POST", f"/api/runs/{run_record.id}/derived-metrics"),
        run_id=run_record.id,
        quality=None,
        actor=principal_factory("viewer"),
        db=db,
    )

    assert response.metrics[0].unit == "g/L/(g/L)"
    assert response.metrics[0].value_json["warnings"] == [warning]
    assert response.metrics[1].unit is None
    assert response.metrics[1].value_json["warnings"] == []
    assert response.metrics[2].value_numeric is None
    assert response.metrics[2].unit is None


def test_recompute_run_derived_metrics_labels_units_from_its_own_run(
    monkeypatch, principal_factory, http_request
):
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

    response = analysis.recompute_run_derived_metrics(
        request=http_request("POST", f"/api/runs/{run_record.id}/derived-metrics/recompute"),
        run_id=run_record.id,
        payload=DerivedMetricRecomputeRequest(),
        actor=principal_factory("scientist"),
        db=db,
    )

    assert response.metrics[0].unit == "g/L/h"


def test_recompute_run_derived_metrics_returns_created_versions(
    monkeypatch, principal_factory, http_request
):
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

    response = analysis.recompute_run_derived_metrics(
        request=http_request("POST", f"/api/runs/{run_record.id}/derived-metrics/recompute"),
        run_id=run_record.id,
        payload=DerivedMetricRecomputeRequest(),
        actor=principal_factory("scientist"),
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
                if criterion.operator(getattr(item, criterion.left.key), criterion.right.value)
            ]
        return self


LISTED_WORKSPACE_ID = uuid4()


def _listed_analysis_run(run_id, uploaded_file_id=None) -> AnalysisRun:
    return AnalysisRun(
        id=uuid4(),
        workspace_id=LISTED_WORKSPACE_ID,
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


def _list_analysis_runs(http_request, principal_factory, items, run_id, file_id=None):
    return analysis.list_analysis_runs(
        request=http_request("POST", "/api/analysis-runs"),
        file_id=file_id,
        run_id=run_id,
        limit=50,
        offset=0,
        actor=principal_factory("viewer", workspace_id=LISTED_WORKSPACE_ID),
        db=FakeAnalysisDB(query_sequence=[FilteringQuery(items=items)]),
    )


def test_list_analysis_runs_filters_by_run_id(http_request, principal_factory):
    target_run_id = uuid4()
    target = _listed_analysis_run(target_run_id)
    other = _listed_analysis_run(uuid4())

    response = _list_analysis_runs(http_request, principal_factory, [target, other], target_run_id)

    assert response.total == 1
    assert [item.id for item in response.analysis_runs] == [target.id]
    assert response.has_more is False


def test_list_analysis_runs_returns_empty_list_for_unknown_run_id(http_request, principal_factory):
    existing = _listed_analysis_run(uuid4())

    response = _list_analysis_runs(http_request, principal_factory, [existing], uuid4())

    assert response.total == 0
    assert response.analysis_runs == []
    assert response.has_more is False


def test_list_analysis_runs_narrows_by_file_and_run_together(http_request, principal_factory):
    file_id = uuid4()
    run_id = uuid4()
    matching = _listed_analysis_run(run_id, uploaded_file_id=file_id)
    same_file_other_run = _listed_analysis_run(uuid4(), uploaded_file_id=file_id)
    items = [matching, same_file_other_run]

    both = _list_analysis_runs(http_request, principal_factory, items, run_id, file_id=file_id)
    mismatched = _list_analysis_runs(
        http_request, principal_factory, items, uuid4(), file_id=file_id
    )

    # The filters narrow together; a second `elif` branch would ignore one.
    assert [item.id for item in both.analysis_runs] == [matching.id]
    assert mismatched.analysis_runs == []


def test_analysis_run_stores_numpy_tuple_and_mapping_parameters_as_plain_json():
    product = _metric("product", "Product", "product", basis="mass")
    substrate = _metric("substrate", "Substrate", "substrate", basis="mass")
    run_id = uuid4()
    rows = [
        (_measurement(product, 0.0, 0.0), product),
        (_measurement(product, 2.0, 2.0), product),
        (_measurement(substrate, 0.0, 10.0), substrate),
        (_measurement(substrate, 2.0, 4.0), substrate),
    ]
    for measurement, _ in rows:
        measurement.run_id = run_id
    db = FakeAnalysisDB(
        query_sequence=[
            FakeQuery(items=[product, substrate]),
            FakeQuery(items=_eligible(rows)),
        ]
    )

    execution = AnalysisService().run_run_analysis(
        db,
        run_record=SimpleNamespace(id=run_id, workspace_id=uuid4()),
        quality_filter=None,
        parameters={
            "window": np.float64(1.5),
            "bounds": (np.int64(2), 3),
            "options": MappingProxyType({"smooth": np.bool_(True), "lags": (np.int32(1),)}),
        },
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert json.dumps(execution.analysis_run.parameters, sort_keys=True) == (
        '{"bounds": [2, 3], "options": {"lags": [1], "smooth": true}, "window": 1.5}'
    )


def test_derived_metric_stores_numpy_tuple_and_mapping_outputs_as_plain_json():
    analysis_run = _single_result_analysis_run(uuid4())
    analysis_run.results[0].scalar_outputs = {
        "growth_rate": np.float64(0.25),
        "fit": MappingProxyType({"points": np.int64(4), "range": (np.float32(0.5), 2)}),
    }
    analysis_run.results[0].warnings = (MappingProxyType({"code": "sparse_data"}),)

    metrics = DerivedMetricService().materialize_analysis_run(
        FakeAnalysisDB(),
        analysis_run=analysis_run,
        lineage_hash="current-hash",
    )

    assert metrics[0].value_numeric == 0.25
    assert json.dumps(metrics[0].value_json, sort_keys=True) == (
        '{"scalar_outputs": {"fit": {"points": 4, "range": [0.5, 2]}, "growth_rate": 0.25}, '
        '"series_outputs": {}, "warnings": [{"code": "sparse_data"}], "window_outputs": {}}'
    )


def test_lineage_hash_reads_numpy_tuple_and_mapping_measurement_json_as_plain_json():
    run_id = uuid4()
    measurement = _lineage_measurement(
        run_id,
        UUID("00000000-0000-0000-0000-0000000000b2"),
        1.0,
    )
    measurement.id = UUID("00000000-0000-0000-0000-0000000000a1")
    measurement.value_json = MappingProxyType(
        {"reading": np.float64(2.5), "replicates": (np.int64(1), 2)}
    )

    lineage_hash = DerivedMetricService().current_lineage_hash(
        FakeAnalysisDB(measurements=[measurement]),
        run_id=run_id,
    )

    canonical = (
        '[{"roles":{"biomass":[],"peak":[],"product":[],"substrate":[]}},'
        '{"id":"00000000-0000-0000-0000-0000000000a1",'
        '"measurement_type_id":"00000000-0000-0000-0000-0000000000b2",'
        '"measurement_type_version":1,"quality":"good","time_hours":1.0,'
        '"value_json":{"reading":2.5,"replicates":[1,2]},'
        '"value_numeric":1.0,"value_text":null}]'
    )
    assert lineage_hash == hashlib.sha256(canonical.encode()).hexdigest()


def test_lineage_hash_digest_matches_the_stored_format():
    class RoleMetricsAnalysisService:
        def metrics_by_role(self, db):
            return {
                "biomass": [
                    SimpleNamespace(id=UUID("00000000-0000-0000-0000-0000000000b3"), code="od600"),
                    SimpleNamespace(id=UUID("00000000-0000-0000-0000-0000000000b1"), code="cdw"),
                ],
                "product": [
                    SimpleNamespace(id=UUID("00000000-0000-0000-0000-0000000000b2"), code="titer")
                ],
                "substrate": [],
                "peak": [],
            }

    run_id = UUID("00000000-0000-0000-0000-0000000000c1")
    measurements = [
        SimpleNamespace(
            id=UUID("00000000-0000-0000-0000-0000000000a1"),
            run_id=run_id,
            measurement_type_id=UUID("00000000-0000-0000-0000-0000000000b1"),
            measurement_type_version=1,
            quality="good",
            time_hours=0.5,
            value_numeric=1.25,
            value_text=None,
            value_json=None,
        ),
        SimpleNamespace(
            id=UUID("00000000-0000-0000-0000-0000000000a2"),
            run_id=run_id,
            measurement_type_id=UUID("00000000-0000-0000-0000-0000000000b2"),
            measurement_type_version=2,
            quality="suspect",
            time_hours=2.0,
            value_numeric=None,
            value_text="7.1",
            value_json={"reading": 6.8, "probe": "A"},
        ),
    ]

    lineage_hash = DerivedMetricService(RoleMetricsAnalysisService()).current_lineage_hash(
        FakeAnalysisDB(measurements=measurements),
        run_id=run_id,
    )

    assert lineage_hash == "c3c5d7f3abe59118add87b972eeba869917380f91500ae112b87d54d3b2143e2"
