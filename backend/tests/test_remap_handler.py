"""Direct tests for the metric remap curation handler."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.audit_context import AuditContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget


class FakeQuery:
    """Minimal query double for RemapHandler tests."""

    def __init__(self, items, *, count_value=None):
        self.items = list(items)
        self.count_value = count_value if count_value is not None else len(self.items)

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def first(self):
        return self.items[0] if self.items else None

    def count(self):
        return self.count_value


class FakeSession:
    """Small session double for handler tests."""

    def __init__(self, *, mapping, metrics, units, data_source):
        self.mapping = mapping
        self.metrics = {metric.id: metric for metric in metrics}
        self.metrics_by_code = {metric.code: metric for metric in metrics}
        self.units = {unit.id: unit for unit in units}
        self.units_by_symbol = {unit.symbol: unit for unit in units}
        self.data_source = data_source
        self.actions = {}
        self.jobs = {}
        self.added = []
        self.flush_count = 0
        self.rollback_count = 0

    def get(self, model, value):
        key = value if isinstance(value, UUID) else UUID(str(value))
        if model is MetricMapping and key == self.mapping.id:
            return self.mapping
        if model is MeasurementType:
            return self.metrics.get(key)
        if model is Unit:
            return self.units.get(key)
        if model is DataSource and key == self.data_source.id:
            return self.data_source
        if model is CurationAction:
            return self.actions.get(key)
        return None

    def query(self, model):
        if model is MetricMapping:
            return FakeQuery([self.mapping])
        if model is MeasurementType:
            return FakeQuery(list(self.metrics_by_code.values()))
        if model is Unit:
            return FakeQuery(list(self.units_by_symbol.values()))
        if model is MeasurementRaw:
            return FakeQuery([], count_value=3)
        if model is Measurement:
            return FakeQuery([], count_value=3)
        raise AssertionError(f"Unexpected query for {model!r}")

    def add(self, value):
        if isinstance(value, CurationAction) and value.id is None:
            value.id = uuid4()
        if isinstance(value, CurationAction):
            self.actions[value.id] = value
        if isinstance(value, IngestionJob) and value.id is None:
            value.id = uuid4()
        if isinstance(value, IngestionJob):
            self.jobs[value.id] = value
        self.added.append(value)

    def flush(self):
        self.flush_count += 1

    def rollback(self):
        self.rollback_count += 1

    def begin_nested(self):
        return _NoopTransaction()


class _NoopTransaction:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class FakePipeline:
    """Fake ingestion pipeline that records direct handler calls."""

    calls = []

    def __init__(self, db):
        self.db = db

    def reprocess(
        self,
        data_source_id,
        actor,
        ctx=None,
        job=None,
        workspace_id=None,
    ):
        FakePipeline.calls.append(
            {
                "data_source_id": data_source_id,
                "actor": actor,
                "ctx": ctx,
                "job": job,
            }
        )
        if job is not None:
            job.status = "completed"
            job.current_step = "curate"
            job.error_message = None
            return job
        return SimpleNamespace(
            id=uuid4(),
            data_source_id=UUID(str(data_source_id)),
            status="completed",
            current_step="curate",
            error_message=None,
        )


@pytest.fixture(autouse=True)
def _reset_pipeline():
    FakePipeline.calls = []


def _fixture():
    data_source_id = uuid4()
    data_source = DataSource(
        id=data_source_id,
        run_id=uuid4(),
        source_type="csv_upload",
        source_name="remap.csv",
    )
    old_metric = MeasurementType(
        id=uuid4(),
        code="old_metric",
        name="Old Metric",
        current_version=1,
        is_active=True,
    )
    new_metric = MeasurementType(
        id=uuid4(),
        code="new_metric",
        name="New Metric",
        current_version=1,
        is_active=True,
    )
    unit = Unit(id=uuid4(), symbol="AU", name="absorbance unit", unit_type="signal")
    mapping = MetricMapping(
        id=uuid4(),
        data_source_id=data_source_id,
        column_name="OD 600 (AU)",
        measurement_type_id=old_metric.id,
        unit_id=None,
        resolution_method="auto_created",
        confidence=0.0,
        candidates_json=["old_metric"],
        is_confirmed=False,
    )
    db = FakeSession(
        mapping=mapping,
        metrics=[new_metric, old_metric],
        units=[unit],
        data_source=data_source,
    )
    return SimpleNamespace(
        db=db,
        data_source=data_source,
        mapping=mapping,
        old_metric=old_metric,
        new_metric=new_metric,
        unit=unit,
    )


def _handler(db) -> RemapHandler:
    return RemapHandler(
        db,
        pipeline_cls=FakePipeline,
        log_event_fn=lambda *args, **kwargs: True,
    )


def _ctx() -> AuditContext:
    return AuditContext(actor_name="curator", source="test")


def test_remap_handler_apply_reprocesses_mapping():
    """RemapHandler.apply should mutate mapping identity and record lineage."""
    fixture = _fixture()
    target = RemapTarget(
        measurement_type_code="new_metric",
        unit_symbol="AU",
        selection_query={"metric_mapping_id": str(fixture.mapping.id)},
    )

    action = _handler(fixture.db).apply(
        fixture.mapping,
        ctx=_ctx(),
        target=target,
        reason="Column review",
    )

    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert fixture.mapping.unit_id == fixture.unit.id
    assert fixture.mapping.is_confirmed is True
    assert action.action_type == "remap_metric"
    assert action.selection_query == {"metric_mapping_id": str(fixture.mapping.id)}
    assert action.before_state["mapping"]["measurement_type_code"] == "old_metric"
    assert action.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert action.after_state["reprocess_job"]["status"] == "completed"
    assert FakePipeline.calls[0]["ctx"].actor_name == "curator"


def test_remap_handler_reverse_replays_previous_mapping():
    """RemapHandler.reverse should restore the prior mapping and reprocess."""
    fixture = _fixture()
    handler = _handler(fixture.db)
    action = handler.apply(
        fixture.mapping,
        ctx=_ctx(),
        target=RemapTarget(measurement_type_code="new_metric", unit_symbol="AU"),
        reason="Column review",
    )

    reversal = handler.reverse(action, ctx=_ctx(), reason="Wrong target metric")

    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.mapping.unit_id is None
    assert fixture.mapping.resolution_method == "auto_created"
    assert action.status == "reversed"
    assert action.reversed_by_action_id == reversal.id
    assert reversal.action_type == "reverse_action"
    assert reversal.reversed_action_id == action.id
    assert len(FakePipeline.calls) == 2
