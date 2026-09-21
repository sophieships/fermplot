"""Direct tests for the metric remap curation handler."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.models.domain import (
    DataSource,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.audit_context import AuditContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from tests.db_doubles import FakeRemapSession


class FakePipeline:
    """Fake ingestion pipeline that records direct handler calls."""

    calls = []

    def __init__(self, db, **kwargs):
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
    db = FakeRemapSession(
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
