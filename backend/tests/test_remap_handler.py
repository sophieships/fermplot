"""Direct tests for the metric remap curation handler."""

from uuid import uuid4

import pytest

from app.services.audit_context import AuditContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from tests.db_doubles import FakePipeline, remap_fixture


@pytest.fixture(autouse=True)
def _reset_pipeline():
    FakePipeline.reset()


def _fixture():
    return remap_fixture(uuid4())


def _handler(fixture) -> RemapHandler:
    return RemapHandler(
        fixture.db,
        pipeline_cls=FakePipeline,
        log_event_fn=lambda *args, **kwargs: True,
        workspace_id=fixture.data_source.workspace_id,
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

    action = _handler(fixture).apply(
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
    handler = _handler(fixture)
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
