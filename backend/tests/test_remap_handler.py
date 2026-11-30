"""Direct tests for the metric remap curation handler."""

from uuid import uuid4

import pytest

from app.services.audit_context import AuditContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import CurationNotFoundError
from tests.db_doubles import FakePipeline, remap_fixture


def _fixture():
    return remap_fixture(uuid4())


def _handler(fixture) -> RemapHandler:
    return RemapHandler(
        fixture.db,
        pipeline_cls=FakePipeline,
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
    assert fixture.mapping.unit_origin == "mapping"
    assert fixture.mapping.is_confirmed is True
    assert action.action_type == "remap_metric"
    assert action.selection_query == {"metric_mapping_id": str(fixture.mapping.id)}
    assert action.before_state["mapping"]["measurement_type_code"] == "old_metric"
    assert action.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert action.after_state["mapping"]["unit_origin"] == "mapping"
    assert action.after_state["reprocess_job"]["status"] == "completed"
    assert FakePipeline.calls[0]["ctx"].actor_name == "curator"


def test_remap_handler_refuses_a_mapping_from_another_workspace():
    FakePipeline.reset()
    fixture = _fixture()
    handler = RemapHandler(fixture.db, pipeline_cls=FakePipeline, workspace_id=uuid4())
    target = RemapTarget(measurement_type_code="new_metric", unit_symbol="AU")

    with pytest.raises(CurationNotFoundError):
        handler.apply(fixture.mapping, ctx=_ctx(), target=target, reason="Column review")

    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.mapping.is_confirmed is False
    assert FakePipeline.calls == []
