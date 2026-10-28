"""Tests for remap_metric curation actions queued by the service and run by the worker."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation.remap_handler import RemapTarget
from app.services.curation_errors import (
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.workers.ingestion import IngestionWorker
from app.models.domain import (
    DataSource,
    MeasurementType,
    MetricMapping,
    Unit,
)
from tests.db_doubles import FakePipeline, FakeRemapSession

CTX = AuditContext(actor_name="curator", source="test")


@pytest.fixture(autouse=True)
def _reset_pipeline():
    FakePipeline.reset()


def _fixture(workspace_id=LEGACY_QUARANTINE_ID):
    data_source_id = uuid4()
    data_source = DataSource(
        id=data_source_id,
        workspace_id=workspace_id,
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
        service=CorrectionService(db, workspace_id=workspace_id),
        data_source=data_source,
        mapping=mapping,
        old_metric=old_metric,
        new_metric=new_metric,
        unit=unit,
    )


def _run(fixture, job):
    return IngestionWorker(fixture.db, pipeline_cls=FakePipeline).run_job(job, actor="worker")


def _remap(fixture, reason="Column was OD 600", **target):
    job = fixture.service.queue_remap(
        fixture.mapping,
        ctx=CTX,
        reason=reason,
        target=RemapTarget(
            measurement_type_code=target.pop("measurement_type_code", "new_metric"),
            selection_query={"metric_mapping_id": str(fixture.mapping.id)},
            **target,
        ),
    )
    return job, _run(fixture, job)


def test_queueing_a_remap_changes_nothing_until_the_job_runs():
    fixture = _fixture()

    job = fixture.service.queue_remap(
        fixture.mapping,
        ctx=CTX,
        reason="Column was OD 600",
        target=RemapTarget(measurement_type_code="new_metric", unit_symbol="AU"),
    )

    assert (job.status, job.max_attempts, job.actor) == ("pending", 1, "curator")
    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.db.actions == {}
    assert FakePipeline.calls == []


@pytest.mark.parametrize("target,refusal", [
    ({"unit_symbol": "furlong"}, CurationNotFoundError),
    ({"unit_symbol": "AU", "clear_unit": True}, CurationValidationError),
    ({"confirm_mapping": False}, CurationValidationError),
])
def test_queueing_refuses_a_remap_the_job_would_fail_on(target, refusal):
    fixture = _fixture()

    with pytest.raises(refusal):
        fixture.service.queue_remap(
            fixture.mapping,
            ctx=CTX,
            reason="Review",
            target=RemapTarget(measurement_type_code="new_metric", **target),
        )

    assert fixture.db.jobs == {}


def test_remap_metric_updates_mapping_and_reprocesses_data_source():
    fixture = _fixture()
    FakePipeline.replay_summary = {
        "replayed_action_ids": ["replayed-action"],
        "orphaned_action_ids": ["orphaned-action"],
    }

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
    assert job.step_details["worker"]["curation_action_id"] == str(action.id)
    assert FakePipeline.calls[0]["data_source_id"] == str(fixture.data_source.id)


def test_remap_records_action_and_job_in_the_service_workspace():
    workspace_id = uuid4()
    fixture = _fixture(workspace_id)

    job, action = _remap(fixture, reason="Owner inheritance")

    assert action.workspace_id == workspace_id
    assert job.step_details["worker"]["workspace_id"] == str(workspace_id)


def test_retrying_completed_remap_job_does_not_duplicate_curation_action():
    fixture = _fixture()
    job, action = _remap(fixture)

    assert _run(fixture, job) is job
    assert list(fixture.db.actions.values()) == [action]


def test_column_mapping_is_selected_by_source_and_column():
    fixture = _fixture()

    mapping = fixture.service.load_column_mapping(fixture.data_source.id, "OD 600 (AU)")

    assert mapping is fixture.mapping


def test_remap_metric_failure_records_failed_action_without_silent_success():
    fixture = _fixture()
    FakePipeline.should_fail = True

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
    failed_job_id = UUID(action.after_state["reprocess_job"]["id"])
    failed_job = fixture.db.jobs[failed_job_id]
    assert failed_job.status == "dead_letter"
    assert failed_job.failure_kind == "permanent"
    assert failed_job.terminal_failure is True
    assert failed_job.error_detail["mapping_id"] == str(fixture.mapping.id)
    assert failed_job.error_detail["column_name"] == fixture.mapping.column_name
    assert failed_job.error_detail["worker_failure"]["error_type"] == "RemapMetricError"
    assert len(fixture.db.jobs) == 1
    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.db.rollback_count == 0


@pytest.mark.acceptance
def test_reverse_remap_metric_restores_previous_mapping_and_reprocesses():
    fixture = _fixture()
    _, remap_action = _remap(fixture, unit_symbol="AU")

    job = fixture.service.reverse_action(remap_action.id, ctx=CTX, reason="Wrong target metric")
    assert remap_action.status == "applied"
    reversal = _run(fixture, job)

    assert (job.max_attempts, job.step_details["worker"]["kind"]) == (1, "reverse_remap")
    assert fixture.mapping.measurement_type_id == fixture.old_metric.id
    assert fixture.mapping.unit_id is None
    assert fixture.mapping.resolution_method == "auto_created"
    assert fixture.mapping.is_confirmed is False
    assert remap_action.status == "reversed"
    assert remap_action.reversed_by_action_id == reversal.id
    assert reversal.action_type == "reverse_action"
    assert reversal.reversed_action_id == remap_action.id
    assert len(FakePipeline.calls) == 2


def test_reverse_remap_metric_failure_records_failed_reversal():
    fixture = _fixture()
    _, remap_action = _remap(fixture, unit_symbol="AU")
    job = fixture.service.reverse_action(remap_action.id, ctx=CTX, reason="Wrong target metric")
    FakePipeline.should_fail = True

    with pytest.raises(RemapMetricError) as exc_info:
        _run(fixture, job)

    failed_reversal = exc_info.value.action
    assert failed_reversal.action_type == "reverse_action"
    assert failed_reversal.status == "failed"
    assert failed_reversal.reversed_action_id == remap_action.id
    assert failed_reversal.after_state["reprocess_job"]["status"] == "failed"
    assert failed_reversal.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert remap_action.status == "applied"
