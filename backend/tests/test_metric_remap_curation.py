"""Tests for remap_metric curation actions."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.auth import require_auth
from app.db.database import get_db
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.main import app
from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitAlias,
)
from app.schemas.auth import Principal
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService, RemapMetricError
from app.services.run_data_revisions import RunDataRevision
from app.workers.ingestion import IngestionWorker


class FakeQuery:
    """Minimal query double for remap service tests."""

    def __init__(self, items, *, count_value=None):
        self.items = list(items)
        self.count_value = count_value if count_value is not None else len(self.items)
        self.filters = []

    def filter(self, *args, **kwargs):
        self.filters.extend(args)
        return self

    def join(self, *args, **kwargs):
        return self

    def first(self):
        return self.items[0] if self.items else None

    def count(self):
        return self.count_value

    def all(self):
        return list(self.items)


class FakeSession:
    """Small session double for CorrectionService remap tests."""

    def __init__(
        self,
        *,
        mapping,
        metrics,
        units,
        data_source,
        raw_count=3,
        curated_count=3,
    ):
        self.mapping = mapping
        self.metrics = {metric.id: metric for metric in metrics}
        self.metrics_by_code = {metric.code: metric for metric in metrics}
        self.units = {unit.id: unit for unit in units}
        self.units_by_symbol = {unit.symbol: unit for unit in units}
        self.data_source = data_source
        self.raw_count = raw_count
        self.curated_count = curated_count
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
        if model is UnitAlias:
            return FakeQuery([])
        if model is MeasurementRaw:
            return FakeQuery([], count_value=self.raw_count)
        if model is Measurement:
            return FakeQuery([], count_value=self.curated_count)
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

    def execute(self, statement):
        self.added.append(statement)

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
    """Fake ingestion pipeline that records reprocess calls."""

    calls = []
    should_fail = False
    replay_summary = {"replayed_action_ids": [], "orphaned_action_ids": []}

    def __init__(self, db, workspace_id=None, **kwargs):
        self.db = db
        self.workspace_id = workspace_id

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
                "workspace_id": workspace_id,
            }
        )
        if FakePipeline.should_fail:
            raise RuntimeError("source file missing")
        if job is not None:
            job.status = "completed"
            job.current_step = "curate"
            job.error_message = None
            details = dict(job.step_details or {})
            details["curation_replay"] = dict(FakePipeline.replay_summary)
            job.step_details = details
            return job
        return SimpleNamespace(
            id=uuid4(),
            data_source_id=UUID(str(data_source_id)),
            status="completed",
            current_step="curate",
            error_message=None,
        )


@pytest.fixture(autouse=True)
def _patch_audit_and_pipeline(monkeypatch):
    FakePipeline.calls = []
    FakePipeline.should_fail = False
    FakePipeline.replay_summary = {
        "replayed_action_ids": [],
        "orphaned_action_ids": [],
    }
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        "app.services.correction_service.IngestionPipeline",
        FakePipeline,
    )


def _fixture():
    data_source_id = uuid4()
    data_source = DataSource(
        id=data_source_id,
        workspace_id=LEGACY_QUARANTINE_ID,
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


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="curator",
        principal_type="service",
        roles=["admin"],
    )


def _action(**overrides):
    workspace_id = uuid4()
    run_id = uuid4()
    values = {
        "id": uuid4(),
        "action_type": "remap_metric",
        "status": "applied",
        "actor": "curator",
        "reason": "Column review",
        "note": None,
        "affected_measurement_ids": [],
        "target_identity": None,
        "selection_query": {"metric_mapping_id": str(uuid4())},
        "before_state": {"mapping": {}},
        "after_state": {"mapping": {}, "reprocess_job": {"status": "completed"}},
        "audit_target_metadata": {
            "mapping_id": str(uuid4()),
            "run_ids": [str(run_id)],
        },
        "workspace_id": workspace_id,
        "reversed_action_id": None,
        "reversed_by_action_id": None,
        "created_at": None,
        "updated_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeCorrectionService:
    """Fake service used by remap API tests."""

    instances = []

    def __init__(self, db, workspace_id=None):
        self.db = db
        self.workspace_id = workspace_id
        self.calls = []
        FakeCorrectionService.instances.append(self)

    def remap_metric(self, mapping_id, **kwargs):
        self.calls.append(("remap_metric", mapping_id, kwargs))
        return _action(selection_query={"metric_mapping_id": str(mapping_id)})


def test_remap_metric_mapping_endpoint_calls_correction_service(monkeypatch):
    from app.api.endpoints import curation

    FakeCorrectionService.instances = []
    db = SimpleNamespace(commit=lambda: None, rollback=lambda: None)
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(curation, "CorrectionService", FakeCorrectionService)
    monkeypatch.setattr(
        curation,
        "bump_run_data_revisions",
        lambda db, *, workspace_id, run_ids: tuple(
            RunDataRevision(run_id=run_id, data_revision=1) for run_id in run_ids
        ),
    )
    mapping_id = uuid4()
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/curation/metric-mappings/{mapping_id}/remap",
                json={
                    "measurement_type_code": "new_metric",
                    "unit_symbol": "AU",
                    "reason": "Column review",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["action_type"] == "remap_metric"
    assert body["run_data_revisions"][0]["data_revision"] == "1"
    service = FakeCorrectionService.instances[0]
    call_name, call_mapping_id, kwargs = service.calls[0]
    assert call_name == "remap_metric"
    assert call_mapping_id == mapping_id
    assert kwargs["measurement_type_code"] == "new_metric"
    assert kwargs["unit_symbol"] == "AU"
    assert kwargs["confirm_mapping"] is True


def test_remap_metric_updates_mapping_and_reprocesses_data_source():
    fixture = _fixture()
    FakePipeline.replay_summary = {
        "replayed_action_ids": ["replayed-action"],
        "orphaned_action_ids": ["orphaned-action"],
    }

    action = CorrectionService(fixture.db).remap_metric(
        fixture.mapping.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Column was OD 600",
        measurement_type_code="new_metric",
        unit_symbol="AU",
    )

    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert fixture.mapping.unit_id == fixture.unit.id
    assert fixture.mapping.resolution_method == "manual"
    assert fixture.mapping.confidence == 100.0
    assert fixture.mapping.candidates_json == []
    assert fixture.mapping.is_confirmed is True
    assert action.action_type == "remap_metric"
    assert action.target_identity == [
        {
            "kind": "column",
            "data_source_id": str(fixture.mapping.data_source_id),
            "column_name": fixture.mapping.column_name,
        }
    ]
    assert action.status == "applied"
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


def test_dormant_remap_inherits_data_source_workspace():
    fixture = _fixture()
    workspace_id = uuid4()
    fixture.data_source.workspace_id = workspace_id

    action = CorrectionService(fixture.db).remap_metric(
        fixture.mapping.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Owner inheritance",
        measurement_type_code=fixture.new_metric.code,
        confirm_mapping=True,
    )

    assert action.workspace_id == workspace_id
    job = next(iter(fixture.db.jobs.values()))
    assert job.step_details["worker"]["workspace_id"] == str(workspace_id)


def test_retrying_completed_remap_job_does_not_duplicate_curation_action():
    fixture = _fixture()

    action = CorrectionService(fixture.db).remap_metric(
        fixture.mapping.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Column was OD 600",
        measurement_type_code="new_metric",
    )
    job = next(iter(fixture.db.jobs.values()))

    result = IngestionWorker(fixture.db, pipeline_cls=FakePipeline).run_job(
        job,
        actor="curator",
    )

    assert result is job
    assert len(fixture.db.actions) == 1
    assert next(iter(fixture.db.actions.values())) is action


def test_remap_data_source_column_selects_mapping_by_source_column():
    fixture = _fixture()

    action = CorrectionService(fixture.db).remap_data_source_column(
        fixture.data_source.id,
        "OD 600 (AU)",
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Column review",
        measurement_type_code="new_metric",
    )

    assert action.selection_query == {
        "data_source_id": str(fixture.data_source.id),
        "column_name": "OD 600 (AU)",
    }
    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert fixture.mapping.is_confirmed is True
    assert FakePipeline.calls


def test_remap_metric_failure_records_failed_action_without_silent_success():
    fixture = _fixture()
    FakePipeline.should_fail = True

    with pytest.raises(RemapMetricError) as exc_info:
        CorrectionService(fixture.db).remap_metric(
            fixture.mapping.id,
            ctx=AuditContext(actor_name="curator", source="test"),
            reason="Bad remap",
            measurement_type_code="new_metric",
        )

    action = exc_info.value.action
    assert action.action_type == "remap_metric"
    assert action.status == "failed"
    assert action.after_state["reprocess_job"]["status"] == "failed"
    assert action.after_state["error"]["message"] == "source file missing"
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
    service = CorrectionService(fixture.db)
    remap_action = service.remap_metric(
        fixture.mapping.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Column was OD 600",
        measurement_type_code="new_metric",
        unit_symbol="AU",
    )

    reversal = service.reverse_action(
        remap_action.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Wrong target metric",
    )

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
    service = CorrectionService(fixture.db)
    remap_action = service.remap_metric(
        fixture.mapping.id,
        ctx=AuditContext(actor_name="curator", source="test"),
        reason="Column was OD 600",
        measurement_type_code="new_metric",
        unit_symbol="AU",
    )
    FakePipeline.should_fail = True

    with pytest.raises(RemapMetricError) as exc_info:
        service.reverse_action(
            remap_action.id,
            ctx=AuditContext(actor_name="curator", source="test"),
            reason="Wrong target metric",
        )

    failed_reversal = exc_info.value.action
    assert failed_reversal.action_type == "reverse_action"
    assert failed_reversal.status == "failed"
    assert failed_reversal.reversed_action_id == remap_action.id
    assert failed_reversal.after_state["reprocess_job"]["status"] == "failed"
    assert failed_reversal.after_state["mapping"]["measurement_type_code"] == "new_metric"
    assert fixture.mapping.measurement_type_id == fixture.new_metric.id
    assert remap_action.status == "applied"
