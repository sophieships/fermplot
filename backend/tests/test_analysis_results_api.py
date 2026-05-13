"""Tests for persisted analysis run APIs and service boundary."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from starlette.requests import Request

from app.api.endpoints import analysis
from app.models.domain import AnalysisResult, AnalysisRun, Run, UploadedFile
from app.schemas.analysis_results import AnalysisRunCreate
from app.schemas.auth import Principal
from app.services.analysis_results import AnalysisService
from app.services.audit_context import AuditContext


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
        query_sequence=None,
    ):
        self.file_record = file_record
        self.run_record = run_record
        self.analysis_runs = list(analysis_runs or [])
        self.query_sequence = list(query_sequence or [])
        self.added = []
        self.committed = False

    def query(self, *models):
        if self.query_sequence:
            return self.query_sequence.pop(0)
        if models == (UploadedFile,):
            return FakeQuery(first_item=self.file_record)
        if models == (AnalysisRun,):
            return FakeQuery(items=self.analysis_runs)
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

    def flush(self):
        now = datetime.now(timezone.utc)
        for value in self.added:
            if getattr(value, "created_at", None) is None:
                value.created_at = now

    def commit(self):
        self.committed = True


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
    file_record = SimpleNamespace(id=uuid4(), filename="analysis.csv")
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
    assert execution.analysis_run.quality_filter == ["good"]
    assert execution.analysis_run.selected_variables["biomass"]["code"] == "biomass"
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
    file_record = SimpleNamespace(id=uuid4(), filename="analysis.csv")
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
    file_record = SimpleNamespace(id=uuid4(), filename="analysis.csv")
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

    execution = AnalysisService().run_run_analysis(
        db,
        run_record=SimpleNamespace(id=run_id),
        quality_filter=None,
        parameters=None,
        ctx=AuditContext(actor_name="tester", source="test"),
    )

    assert execution.analysis_run.run_id == run_id
    assert execution.analysis_run.uploaded_file_id is None
    assert execution.analysis_run.input_query["source"] == "run"
    assert execution.legacy_response["run_id"] == str(run_id)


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
