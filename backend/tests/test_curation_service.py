"""Tests for curated measurement corrections."""

from uuid import UUID, uuid4

import pytest

from app.models.domain import CurationAction, Measurement, MeasurementNormalized, MeasurementRaw
from app.services.correction_service import CorrectionService


class FakeSession:
    """Small session double for CorrectionService unit tests."""

    def __init__(self, measurements=None):
        self.measurements = {measurement.id: measurement for measurement in measurements or []}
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

    def flush(self):
        self.flush_count += 1


def _measurement(**overrides):
    values = {
        "id": uuid4(),
        "measurement_type_id": uuid4(),
        "time_hours": 1.0,
        "quality": "good",
        "value_numeric": 1.25,
        "measurement_metadata": {"variable_name": "od600"},
    }
    values.update(overrides)
    return Measurement(**values)


def test_mark_invalid_updates_curated_measurements_and_records_action(monkeypatch):
    """Executable quality corrections should mutate curated rows only."""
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
    db = FakeSession([measurement])
    audit_calls = []
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs) or True,
    )

    action = CorrectionService(db).mark_invalid(
        [measurement.id],
        actor="scientist@example.test",
        reason="Probe fouling confirmed",
    )

    assert measurement.quality == "bad"
    assert raw.value_numeric == 1.25
    assert normalized.quality == "good"
    assert action.action_type == "mark_invalid"
    assert action.affected_measurement_ids == [str(measurement.id)]
    assert action.before_state["measurements"][0]["quality"] == "good"
    assert action.after_state["measurements"][0]["quality"] == "bad"
    assert audit_calls[0]["target_type"] == "curation_action"


def test_add_deviation_note_is_ledger_only(monkeypatch):
    """Deviation notes should not mutate curated measurement values or quality."""
    measurement = _measurement(quality="suspect", value_numeric=7.2)
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )

    action = CorrectionService(db).add_deviation_note(
        [measurement.id],
        actor="scientist@example.test",
        note="Sample pulled during feed transition",
    )

    assert measurement.quality == "suspect"
    assert measurement.value_numeric == 7.2
    assert action.action_type == "add_deviation_note"
    assert action.note == "Sample pulled during feed transition"
    assert action.before_state == action.after_state


def test_edit_value_preserves_before_state_and_reverse_restores(monkeypatch):
    """Reversal should restore the curated state captured before edit_value."""
    measurement = _measurement(value_numeric=1.0, quality="good")
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db)

    edit_action = service.edit_value(
        measurement.id,
        actor="scientist@example.test",
        reason="Manual dilution correction",
        value_numeric=2.5,
    )

    assert measurement.value_numeric == 2.5
    assert edit_action.before_state["measurements"][0]["value_numeric"] == 1.0
    assert edit_action.after_state["measurements"][0]["value_numeric"] == 2.5

    reversal = service.reverse_action(
        edit_action.id,
        actor="scientist@example.test",
        reason="Correction entered for wrong row",
    )

    assert measurement.value_numeric == 1.0
    assert edit_action.status == "reversed"
    assert edit_action.reversed_by_action_id == reversal.id
    assert reversal.action_type == "reverse_action"
    assert reversal.reversed_action_id == edit_action.id
    assert reversal.before_state["measurements"][0]["value_numeric"] == 2.5
    assert reversal.after_state["measurements"][0]["value_numeric"] == 1.0


def test_mark_suspect_and_restore_quality_use_locked_vocabulary(monkeypatch):
    """Quality helpers should use only the locked good/suspect/bad vocabulary."""
    measurement = _measurement(quality="good")
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db)

    service.mark_suspect(
        [measurement.id],
        actor="scientist@example.test",
        reason="Outlier pending review",
    )
    assert measurement.quality == "suspect"

    service.restore_quality(
        [measurement.id],
        actor="scientist@example.test",
        reason="Instrument log cleared the point",
    )
    assert measurement.quality == "good"

    with pytest.raises(ValueError, match="quality must be one of"):
        service.restore_quality(
            [measurement.id],
            actor="scientist@example.test",
            reason="Legacy value should fail",
            quality="questionable",
        )


def test_reverse_action_rejects_non_applied_action(monkeypatch):
    """Actions should not be reversed more than once."""
    measurement = _measurement()
    db = FakeSession([measurement])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    service = CorrectionService(db)
    action = service.mark_invalid(
        [measurement.id],
        actor="scientist@example.test",
        reason="Bad probe",
    )

    service.reverse_action(
        action.id,
        actor="scientist@example.test",
        reason="Undo",
    )

    with pytest.raises(ValueError, match="not applied"):
        service.reverse_action(
            action.id,
            actor="scientist@example.test",
            reason="Undo again",
        )
