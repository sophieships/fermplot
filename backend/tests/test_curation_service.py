"""Tests for curated measurement corrections."""

import os
from uuid import UUID, uuid4
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.domain import (
    CurationAction,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
)
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
)
from tests.db_doubles import FakeQuery, _NoopTransaction
from tests.identity_doubles import FakeQuery as FilteringQuery


class FakeSession:
    """Small session double for CorrectionService unit tests."""

    def __init__(self, measurements=None, lineages=None):
        self.measurements = {measurement.id: measurement for measurement in measurements or []}
        self.lineages = lineages or []
        self.current_target_rows = [
            (measurement, None) for measurement in self.measurements.values()
        ]
        self.actions = {}
        self.added = []
        self.flush_count = 0

    def get(self, model, value):
        key = value if isinstance(value, UUID) else UUID(str(value))
        if model is Measurement:
            return self.measurements.get(key)
        if model is CurationAction:
            return self.actions.get(key)
        return None

    def add(self, value):
        if isinstance(value, CurationAction) and value.id is None:
            value.id = uuid4()
        if isinstance(value, CurationAction):
            self.actions[value.id] = value
        self.added.append(value)

    def query(self, *entities):
        if (
            len(entities) == 2
            and entities[0] is Measurement
            and entities[1] is MeasurementRaw
        ):
            return FakeQuery(self.current_target_rows)
        if len(entities) == 1 and entities[0] is Measurement:
            return FilteringQuery(self.measurements.values())
        if len(entities) == 1 and entities[0] is CurationAction:
            return FilteringQuery(self.actions.values())
        return FakeQuery(self.lineages)

    def flush(self):
        self.flush_count += 1

    def begin_nested(self):
        return _NoopTransaction()


def _measurement(**overrides):
    values = {
        "id": uuid4(),
        "workspace_id": LEGACY_QUARANTINE_ID,
        "measurement_type_id": uuid4(),
        "time_hours": 1.0,
        "quality": "good",
        "value_numeric": 1.25,
        "measurement_metadata": {"variable_name": "od600"},
    }
    values.update(overrides)
    return Measurement(**values)


def _ctx(actor: str = "scientist@example.test") -> AuditContext:
    return AuditContext(actor_name=actor, source="test")


def test_mark_invalid_updates_curated_measurements_and_records_action(monkeypatch):
    measurement = _measurement()
    raw = MeasurementRaw(
        id=uuid4(),
        job_id=uuid4(),
        data_source_id=uuid4(),
        row_index=0,
        column_name="OD600",
        value_numeric=1.25,
    )
    normalized = MeasurementNormalized(
        id=uuid4(),
        raw_measurement_id=raw.id,
        job_id=raw.job_id,
        data_source_id=raw.data_source_id,
        measurement_type_id=measurement.measurement_type_id,
        time_hours=1.0,
        quality="good",
        value_numeric=1.25,
    )
    measurement.normalized_measurement_id = normalized.id
    db = FakeSession(
        [measurement],
        lineages=[
            SimpleNamespace(
                id=normalized.id,
                data_source_id=raw.data_source_id,
                row_index=raw.row_index,
                column_name=raw.column_name,
            )
        ],
    )
    audit_calls = []
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs) or True,
    )

    action = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).mark_invalid(
        [measurement.id],
        ctx=_ctx(),
        reason="Probe fouling confirmed",
    )

    assert measurement.quality == "bad"
    assert raw.value_numeric == 1.25
    assert normalized.quality == "good"
    assert action.action_type == "mark_invalid"
    assert action.affected_measurement_ids == [str(measurement.id)]
    assert action.target_identity == [
        {
            "kind": "measurement",
            "primary": {
                "data_source_id": str(raw.data_source_id),
                "row_index": 0,
                "column_name": "OD600",
            },
            "secondary": {
                "measurement_type_id": str(measurement.measurement_type_id),
                "time_hours": 1.0,
            },
        }
    ]
    assert action.before_state["measurements"][0]["quality"] == "good"
    assert action.after_state["measurements"][0]["quality"] == "bad"
    assert audit_calls[0]["target_type"] == "curation_action"


def test_duplicate_measurement_ids_are_deduped_in_the_ledger(monkeypatch):
    run_id = uuid4()
    file_id = uuid4()
    measurement = _measurement(run_id=run_id, file_id=file_id)
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    action = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).mark_invalid(
        [measurement.id, measurement.id],
        ctx=_ctx(),
        reason="Bad duplicate input",
    )

    assert action.affected_measurement_ids == [str(measurement.id)]
    assert action.audit_target_metadata["measurement_count"] == 1
    assert action.audit_target_metadata["run_ids"] == [str(run_id)]
    assert action.audit_target_metadata["file_ids"] == [str(file_id)]


def test_quality_action_records_only_runs_with_changed_rows(monkeypatch):
    workspace_id = uuid4()
    unchanged_run_id = uuid4()
    changed_run_id = uuid4()
    unchanged = _measurement(
        workspace_id=workspace_id,
        run_id=unchanged_run_id,
        quality="bad",
    )
    changed = _measurement(
        workspace_id=workspace_id,
        run_id=changed_run_id,
        quality="good",
    )
    db = FakeSession([unchanged, changed])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    action = CorrectionService(db, workspace_id=workspace_id).mark_invalid(
        [unchanged.id, changed.id],
        ctx=_ctx(),
        reason="Mixed no-op and changed rows",
    )

    assert action.audit_target_metadata["run_ids"] == sorted(
        [str(unchanged_run_id), str(changed_run_id)]
    )
    assert action.audit_target_metadata["changed_run_ids"] == [str(changed_run_id)]


def test_curation_records_action_and_audit_in_the_service_workspace(monkeypatch):
    workspace_id = uuid4()
    measurement = _measurement(workspace_id=workspace_id)
    db = FakeSession([measurement])
    audit_calls = []
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs) or True,
    )

    action = CorrectionService(db, workspace_id=workspace_id).mark_suspect(
        [measurement.id],
        ctx=_ctx(),
        reason="Review",
    )

    assert action.workspace_id == workspace_id
    assert audit_calls[0]["workspace_id"] == workspace_id


def test_curation_rejects_selection_outside_the_workspace(monkeypatch):
    measurement_a = _measurement(workspace_id=uuid4())
    measurement_b = _measurement(workspace_id=uuid4())
    db = FakeSession([measurement_a, measurement_b])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    with pytest.raises(CurationNotFoundError):
        CorrectionService(db, workspace_id=measurement_a.workspace_id).mark_invalid(
            [measurement_a.id, measurement_b.id],
            ctx=_ctx(),
            reason="Invalid mixed batch",
        )

    assert measurement_a.quality == "good"
    assert measurement_b.quality == "good"


def test_add_deviation_note_is_ledger_only(monkeypatch):
    measurement = _measurement(quality="suspect", value_numeric=7.2)
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    action = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).add_deviation_note(
        [measurement.id],
        ctx=_ctx(),
        note="Sample pulled during feed transition",
    )

    assert measurement.quality == "suspect"
    assert measurement.value_numeric == 7.2
    assert action.action_type == "add_deviation_note"
    assert action.note == "Sample pulled during feed transition"
    assert action.before_state == action.after_state


def test_reverse_deviation_note_requires_no_measurement_identity(monkeypatch):
    measurement = _measurement(quality="suspect", value_numeric=7.2)
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)
    note = service.add_deviation_note(
        [measurement.id],
        ctx=_ctx(),
        note="Sample pulled during feed transition",
    )

    reversal = service.reverse_action(
        note.id,
        ctx=_ctx(),
        reason="The deviation did not occur",
    )

    assert note.status == "reversed"
    assert reversal.affected_measurement_ids == []
    assert reversal.before_state == {"measurements": []}
    assert reversal.after_state == {"measurements": []}
    assert measurement.quality == "suspect"
    assert measurement.value_numeric == 7.2


@pytest.mark.parametrize("current,update,unchanged", [
    ({"value_numeric": 1.25}, {"value_json": []}, (1.25, None, None)),
    ({"value_numeric": 1.25}, {"value_text": "0"}, (1.25, None, None)),
    ({"value_numeric": None, "value_text": ""}, {"value_numeric": 2.5}, (None, "", None)),
    ({"value_numeric": None, "value_text": ""}, {"value_json": []}, (None, "", None)),
    ({"value_numeric": None, "value_json": []}, {"value_numeric": 2.5}, (None, None, [])),
    ({"value_numeric": None, "value_json": []}, {"value_text": "0"}, (None, None, [])),
])
def test_edit_value_refuses_value_kind_changes(current, update, unchanged):
    measurement = _measurement(**current)
    db = FakeSession([measurement])

    with pytest.raises(CurationValidationError) as refused:
        CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).edit_value(
            measurement.id, ctx=_ctx(), reason="Change kind", **update,
        )

    assert refused.value.status == 422
    assert refused.value.detail == {"code": "value_kind_change"}
    assert (measurement.value_numeric, measurement.value_text, measurement.value_json) == unchanged
    assert db.actions == {}


@pytest.mark.acceptance
def test_edit_value_preserves_before_state_and_reverse_restores(monkeypatch):
    measurement = _measurement(value_numeric=1.0, quality="good")
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)

    edit_action = service.edit_value(
        measurement.id,
        ctx=_ctx(),
        reason="Manual dilution correction",
        value_numeric=2.5,
    )

    assert measurement.value_numeric == 2.5
    assert edit_action.before_state["measurements"][0]["value_numeric"] == 1.0
    assert edit_action.after_state["measurements"][0]["value_numeric"] == 2.5

    reversal = service.reverse_action(
        edit_action.id,
        ctx=_ctx(),
        reason="Correction entered for wrong row",
    )

    assert measurement.value_numeric == 1.0
    assert edit_action.status == "reversed"
    assert edit_action.reversed_by_action_id == reversal.id
    assert reversal.action_type == "reverse_action"
    assert reversal.reversed_action_id == edit_action.id
    assert reversal.before_state["measurements"][0]["value_numeric"] == 2.5
    assert reversal.after_state["measurements"][0]["value_numeric"] == 1.0

    with pytest.raises(CurationConflictError, match="cannot be reversed"):
        service.reverse_action(
            reversal.id,
            ctx=_ctx(),
            reason="Reverse the reversal",
        )


def test_reverse_action_rejects_mutating_actions_without_before_state(monkeypatch):
    action = CurationAction(
        id=uuid4(),
        workspace_id=LEGACY_QUARANTINE_ID,
        action_type="edit_value",
        status="applied",
        actor="scientist@example.test",
        reason="missing snapshot",
        before_state=None,
    )
    db = FakeSession()
    db.actions[action.id] = action
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    with pytest.raises(CurationValidationError, match="no reversible measurement state"):
        CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).reverse_action(
            action.id,
            ctx=_ctx(),
            reason="Undo",
        )


def test_audit_failure_rejects_curated_mutation(monkeypatch):
    measurement = _measurement(value_numeric=1.0)
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: False,
    )

    with pytest.raises(RuntimeError, match="audit log write failed"):
        CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID).edit_value(
            measurement.id,
            ctx=_ctx(),
            reason="Audit failure",
            value_numeric=2.0,
        )


def test_mark_suspect_and_restore_quality_use_locked_vocabulary(monkeypatch):
    measurement = _measurement(quality="good")
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)

    service.mark_suspect(
        [measurement.id],
        ctx=_ctx(),
        reason="Outlier pending review",
    )
    assert measurement.quality == "suspect"

    service.restore_quality(
        [measurement.id],
        ctx=_ctx(),
        reason="Instrument log cleared the point",
    )
    assert measurement.quality == "good"

    with pytest.raises(ValueError, match="quality must be one of"):
        service.restore_quality(
            [measurement.id],
            ctx=_ctx(),
            reason="Legacy value should fail",
            quality="questionable",
        )


def test_reverse_action_rejects_non_applied_action(monkeypatch):
    measurement = _measurement()
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)
    action = service.mark_invalid(
        [measurement.id],
        ctx=_ctx(),
        reason="Bad probe",
    )

    service.reverse_action(
        action.id,
        ctx=_ctx(),
        reason="Undo",
    )

    with pytest.raises(CurationConflictError, match="not applied"):
        service.reverse_action(
            action.id,
            ctx=_ctx(),
            reason="Undo again",
        )


@pytest.mark.integration
def test_curation_actions_persist_in_postgres(requires_postgres):
    engine = create_engine(os.environ["DATABASE_URL"])
    SessionLocal = sessionmaker(bind=engine)
    metric_code = f"curation_{uuid4().hex[:12]}"

    with SessionLocal() as db:
        measurement_type = MeasurementType(
            code=metric_code,
            name="Curation Integration Metric",
            data_type="numeric",
        )
        db.add(measurement_type)
        db.flush()
        measurement = Measurement(
            workspace_id=LEGACY_QUARANTINE_ID,
            measurement_type_id=measurement_type.id,
            time_hours=1.0,
            quality="good",
            value_numeric=1.0,
            measurement_metadata={"variable_name": metric_code},
        )
        db.add(measurement)
        db.flush()

        service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)
        mark_action = service.mark_invalid(
            [measurement.id],
            ctx=_ctx("integration-test"),
            reason="Persist mark_invalid",
        )
        edit_action = service.edit_value(
            measurement.id,
            ctx=_ctx("integration-test"),
            reason="Persist edit_value",
            value_numeric=2.0,
        )
        reversal = service.reverse_action(
            edit_action.id,
            ctx=_ctx("integration-test"),
            reason="Persist reverse_action",
        )
        db.commit()

        persisted_mark = db.get(CurationAction, mark_action.id)
        persisted_edit = db.get(CurationAction, edit_action.id)
        persisted_reversal = db.get(CurationAction, reversal.id)
        persisted_measurement = db.get(Measurement, measurement.id)

        assert persisted_mark.action_type == "mark_invalid"
        assert persisted_edit.status == "reversed"
        assert persisted_edit.reversed_by_action_id == persisted_reversal.id
        assert persisted_reversal.reversed_action_id == persisted_edit.id
        assert persisted_measurement.quality == "bad"
        assert persisted_measurement.value_numeric == 1.0
