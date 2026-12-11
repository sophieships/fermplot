"""Metric remap curation, queue admission, and the effect of reversal on source columns."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import IngestionJob
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.initiating_authority import host_operator
from tests.db_doubles import FakePipeline, remap_fixture

CTX = AuditContext(actor_name="curator", source="test")


@pytest.fixture(autouse=True)
def _reset_pipeline():
    FakePipeline.reset()


def _fixture(workspace_id=LEGACY_QUARANTINE_ID):
    fixture = remap_fixture(workspace_id)
    fixture.workspace_id = workspace_id
    fixture.service = CorrectionService(fixture.db, workspace_id=workspace_id)
    fixture.handler = RemapHandler(fixture.db, pipeline_cls=FakePipeline, workspace_id=workspace_id)
    return fixture


def _claimed_job(fixture):
    job = IngestionJob(
        id=uuid4(),
        data_source_id=fixture.data_source.id,
        status="running",
        current_step="claimed",
        step_details={},
        actor="curator",
    )
    fixture.db.add(job)
    return job


def _remap(fixture, reason="Column was OD 600", **target):
    job = _claimed_job(fixture)
    action = fixture.handler.apply(
        fixture.mapping,
        ctx=CTX,
        reason=reason,
        job=job,
        target=RemapTarget(
            measurement_type_code=target.pop("measurement_type_code", "new_metric"),
            selection_query={"metric_mapping_id": str(fixture.mapping.id)},
            **target,
        ),
    )
    return job, action


def _reverse(fixture, action):
    return fixture.handler.reverse(
        action, ctx=CTX, reason="Wrong target metric", job=_claimed_job(fixture)
    )


@pytest.mark.parametrize(
    "target,refusal",
    [
        ({"unit_symbol": "furlong"}, CurationNotFoundError),
        ({"unit_symbol": "AU", "clear_unit": True}, CurationValidationError),
        ({"confirm_mapping": False}, CurationValidationError),
    ],
)
def test_queueing_refuses_a_remap_the_job_would_fail_on(target, refusal):
    fixture = _fixture()

    with pytest.raises(refusal):
        fixture.service.queue_remap(
            fixture.mapping,
            ctx=CTX,
            reason="Review",
            target=RemapTarget(measurement_type_code="new_metric", **target),
            queued_by=host_operator("curator", fixture.workspace_id),
        )

    assert fixture.db.jobs == {}


def test_remap_metric_updates_mapping_and_reprocesses_data_source(monkeypatch):
    fixture = _fixture()
    monkeypatch.setattr(
        FakePipeline,
        "replay_summary",
        {
            "replayed_action_ids": ["replayed-action"],
            "orphaned_action_ids": ["orphaned-action"],
        },
    )

    job, action = _remap(fixture, unit_symbol="AU")

    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert fixture.mapping.unit_id == fixture.unit.id
    assert fixture.mapping.resolution_method == "manual"
    assert fixture.mapping.confidence == 100.0
    assert fixture.mapping.candidates_json == []
    assert fixture.mapping.is_confirmed is True
    assert action.action_type == "remap_metric"
    assert action.actor == "curator"
    assert action.target_identity == [
        {
            "kind": "column",
            "data_source_id": str(fixture.mapping.data_source_id),
            "column_name": fixture.mapping.column_name,
        }
    ]
    assert action.status == "applied"
    assert action.selection_query == {"metric_mapping_id": str(fixture.mapping.id)}
    assert action.before_state["mapping"]["measurement_type_code"] == "old_metric"
    assert action.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert action.after_state["reprocess_job"]["status"] == "completed"
    assert action.after_state["reprocess_job"]["curation_replay"] == {
        "replayed_action_ids": ["replayed-action"],
        "orphaned_action_ids": ["orphaned-action"],
    }
    assert action.audit_target_metadata["mapping_id"] == str(fixture.mapping.id)
    assert action.audit_target_metadata["affected_counts"] == {
        "raw_rows": 3,
        "curated_rows": 3,
    }
    assert FakePipeline.calls[0]["data_source_id"] == str(fixture.data_source.id)


def test_remap_records_its_action_in_the_service_workspace():
    workspace_id = uuid4()
    fixture = _fixture(workspace_id)

    _, action = _remap(fixture, reason="Owner inheritance")

    assert action.workspace_id == workspace_id


def test_remap_metric_failure_records_failed_action_without_silent_success(monkeypatch):
    fixture = _fixture()
    monkeypatch.setattr(FakePipeline, "should_fail", True)

    with pytest.raises(RemapMetricError) as exc_info:
        _remap(fixture, reason="Bad remap")

    action = exc_info.value.action
    assert action.action_type == "remap_metric"
    assert action.status == "failed"
    assert action.after_state["reprocess_job"]["status"] == "failed"
    assert action.after_state["error"]["type"] == "RuntimeError"
    assert "source file missing" not in str(action.after_state)
    assert "source file missing" not in str(exc_info.value)
    assert action.after_state["mapping"]["measurement_type_code"] == "old_metric"
    assert action.after_state is not None
    assert UUID(action.after_state["reprocess_job"]["id"]) in fixture.db.jobs
    assert len(fixture.db.jobs) == 1
    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.db.rollback_count == 0


@pytest.mark.acceptance
def test_reverse_remap_metric_restores_previous_mapping_and_reprocesses():
    fixture = _fixture()
    _, remap_action = _remap(fixture, unit_symbol="AU")

    reversal = _reverse(fixture, remap_action)

    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.mapping.unit_id is None
    assert fixture.mapping.unit_origin is None
    assert fixture.mapping.resolution_method == "fuzzy"
    assert fixture.mapping.is_confirmed is False
    assert remap_action.status == "reversed"
    assert remap_action.reversed_by_action_id == reversal.id
    assert reversal.action_type == "reverse_action"
    assert reversal.reversed_action_id == remap_action.id
    assert len(FakePipeline.calls) == 2


def test_older_remap_cannot_overwrite_a_newer_applied_remap():
    fixture = _fixture()
    fixture.db.database_clock = datetime(2026, 1, 1, tzinfo=UTC)
    _, first = _remap(fixture, measurement_type_code="new_metric")
    fixture.db.database_clock += timedelta(seconds=1)
    _, second = _remap(fixture, measurement_type_code="old_metric", unit_symbol="AU")

    with pytest.raises(CurationConflictError) as caught:
        fixture.service.reverse_action(first.id, ctx=CTX, reason="Reverse the first remap")
    assert caught.value.status == 409
    assert caught.value.detail == {
        "code": "curation_remap_superseded",
        "message": "Reverse the newer remap on this column before reversing this action.",
    }
    with pytest.raises(CurationConflictError):
        _reverse(fixture, first)

    assert fixture.mapping.unit_id == fixture.unit.id
    assert (first.status, second.status) == ("applied", "applied")
    assert len(FakePipeline.calls) == 2

    _reverse(fixture, second)
    _reverse(fixture, first)
    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.mapping.unit_id is None
    assert (first.status, second.status) == ("reversed", "reversed")


def test_reverse_remap_metric_failure_records_failed_reversal(monkeypatch):
    fixture = _fixture()
    _, remap_action = _remap(fixture, unit_symbol="AU")
    monkeypatch.setattr(FakePipeline, "should_fail", True)

    with pytest.raises(RemapMetricError) as exc_info:
        _reverse(fixture, remap_action)

    failed_reversal = exc_info.value.action
    assert failed_reversal.action_type == "reverse_action"
    assert failed_reversal.status == "failed"
    assert failed_reversal.reversed_action_id == remap_action.id
    assert failed_reversal.after_state["reprocess_job"]["status"] == "failed"
    assert failed_reversal.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert remap_action.status == "applied"
