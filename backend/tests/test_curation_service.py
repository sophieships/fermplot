"""The recorded and effective states of corrected and reversed points."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.clock import transaction_now
from app.db.database import SessionLocal
from app.models.domain import CurationAction, MeasurementPointOverride
from app.services.correction_service import CorrectionService
from app.services.curation.points import read_points
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
)
from app.services.curation_target_identity import SourceCell, cell_target_identities
from tests.test_curation_reprocess import _ctx, _upload_and_ingest
from tests.unit_resolution_support import INGEST_WORKSPACE_ID

pytestmark = pytest.mark.integration


@pytest.fixture
def source(requires_postgres, client, monkeypatch, tmp_path: Path) -> dict:
    return _upload_and_ingest(client, monkeypatch, tmp_path)


def _glucose(source: dict, row_index: int = 0) -> SourceCell:
    return SourceCell(UUID(source["data_source_id"]), "Glucose (g/L)", row_index)


def _service(db) -> CorrectionService:
    return CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)


def _state(db, cell: SourceCell) -> tuple[str, float | None]:
    point = read_points(db, INGEST_WORKSPACE_ID, [cell])[cell]
    return point.quality, point.value


def _edit(db, cell: SourceCell, value: float, reason: str = "Transcription fix") -> CurationAction:
    """Edit the point's value as a caller who has just read its metric and unit."""
    point = read_points(db, INGEST_WORKSPACE_ID, [cell])[cell]
    return _service(db).edit_value(
        cell,
        ctx=_ctx(),
        reason=reason,
        value_numeric=value,
        measurement_type_id=point.measurement_type_id,
        unit=point.unit,
    )


def _override_count(db) -> int:
    return db.query(MeasurementPointOverride).count()


def test_mark_invalid_records_the_cell_and_its_states(source):
    cell = _glucose(source)
    with SessionLocal() as db:
        action = _service(db).mark_invalid(
            [cell, cell],
            ctx=_ctx(),
            reason="Bad probe",
            selection_query={"run_id": source["run_id"]},
        )

        assert _state(db, cell) == ("bad", 13.0)
        assert action.target_identity == cell_target_identities([cell])
        assert [
            (
                snapshot["data_source_id"],
                snapshot["column_name"],
                snapshot["row_index"],
                snapshot["quality"],
                snapshot["value_numeric"],
            )
            for state in (action.before_state, action.after_state)
            for snapshot in state["measurements"]
        ] == [
            (source["data_source_id"], "Glucose (g/L)", 0, "good", 13.0),
            (source["data_source_id"], "Glucose (g/L)", 0, "bad", 13.0),
        ]
        assert action.workspace_id == INGEST_WORKSPACE_ID
        assert action.selection_query == {"run_id": source["run_id"]}
        assert action.audit_target_metadata["changed_run_ids"] == [source["run_id"]]


def test_quality_action_that_changes_nothing_names_no_changed_run(source):
    with SessionLocal() as db:
        action = _service(db).restore_quality([_glucose(source)], ctx=_ctx(), reason="Already good")

        assert action.audit_target_metadata["changed_run_ids"] == []
        assert action.audit_target_metadata["run_ids"] == [source["run_id"]]


def test_a_point_of_another_workspace_is_not_found(source):
    with SessionLocal() as db:
        with pytest.raises(CurationNotFoundError, match="Measurement selection not found"):
            CorrectionService(db, workspace_id=uuid4()).mark_invalid(
                [_glucose(source)], ctx=_ctx(), reason="Not mine"
            )
        assert _state(db, _glucose(source)) == ("good", 13.0)


def test_a_cell_that_holds_no_point_is_not_found(source):
    with SessionLocal() as db:
        with pytest.raises(CurationNotFoundError, match="Measurement selection not found"):
            _service(db).mark_suspect(
                [_glucose(source), _glucose(source, row_index=7)],
                ctx=_ctx(),
                reason="Row 7 does not exist",
            )
        assert db.query(CurationAction).count() == 0


def test_deviation_note_changes_no_point_and_reverses_without_one(source):
    cell = _glucose(source)
    with SessionLocal() as db:
        service = _service(db)
        note = service.add_deviation_note(
            [cell], ctx=_ctx(), note="Foam at the probe", reason="Operator log"
        )
        service.mark_suspect([cell], ctx=_ctx(), reason="Later review")

        reversal = service.reverse_action(note.id, ctx=_ctx(), reason="Note was for another run")

        assert note.before_state == note.after_state
        assert note.target_identity == cell_target_identities([cell])
        assert reversal.target_identity is None
        assert reversal.before_state == reversal.after_state == {"measurements": []}
        assert _state(db, cell) == ("suspect", 13.0)
        assert _override_count(db) == 1


@pytest.mark.acceptance
def test_edit_value_preserves_before_state_and_reverse_restores(source):
    cell = _glucose(source)
    with SessionLocal() as db:
        service = _service(db)

        edit_action = _edit(db, cell, 2.5, "Manual dilution correction")

        assert _state(db, cell) == ("good", 2.5)
        assert edit_action.before_state["measurements"][0]["value_numeric"] == 13.0
        assert edit_action.after_state["measurements"][0]["value_numeric"] == 2.5

        reversal = service.reverse_action(
            edit_action.id, ctx=_ctx(), reason="Correction entered for wrong row"
        )

        assert _state(db, cell) == ("good", 13.0)
        assert edit_action.status == "reversed"
        assert edit_action.reversed_by_action_id == reversal.id
        assert reversal.action_type == "reverse_action"
        assert reversal.reversed_action_id == edit_action.id
        assert reversal.before_state["measurements"][0]["value_numeric"] == 2.5
        assert reversal.after_state["measurements"][0]["value_numeric"] == 13.0

        with pytest.raises(CurationConflictError, match="cannot be reversed"):
            service.reverse_action(reversal.id, ctx=_ctx(), reason="Reverse the reversal")
        with pytest.raises(CurationConflictError, match="not applied"):
            service.reverse_action(edit_action.id, ctx=_ctx(), reason="Undo again")


def test_the_edit_applied_last_wins_whichever_transaction_began_first(source):
    cell = _glucose(source)
    with SessionLocal() as began_first, SessionLocal() as began_second:
        transaction_now(began_first)
        _edit(began_second, cell, 7.0, "Applied first")
        began_second.commit()
        _edit(began_first, cell, 9.0, "Applied second")
        began_first.commit()

    with SessionLocal() as db:
        assert _state(db, cell) == ("good", 9.0)


def test_reversal_retires_a_change_without_a_before_state(source):
    with SessionLocal() as db:
        service = _service(db)
        cell = _glucose(source)
        action = service.mark_invalid([cell], ctx=_ctx(), reason="Bad probe")
        action.before_state = None
        db.flush()

        service.reverse_action(action.id, ctx=_ctx(), reason="Undo")

        assert _state(db, cell) == ("good", 13.0)
        assert _override_count(db) == 1


@pytest.mark.parametrize("strict", ["true", "false"], ids=["strict", "non-strict"])
def test_a_correction_whose_audit_fails_commits_nothing(
    source, rejecting_audit, monkeypatch, strict
):
    if strict == "false":
        monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", strict)
    cell = _glucose(source)
    with SessionLocal() as db:
        with pytest.raises(DBAPIError, match="forced audit failure"):
            _edit(db, cell, 2.0, "Audit failure")
        db.commit()

    with SessionLocal() as db:
        assert _state(db, cell) == ("good", 13.0)
        assert _override_count(db) == 0
        assert db.query(CurationAction).count() == 0


def test_restore_quality_refuses_a_quality_outside_the_vocabulary(source):
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="quality must be one of"):
            _service(db).restore_quality(
                [_glucose(source)],
                ctx=_ctx(),
                reason="Legacy value should fail",
                quality="questionable",
            )
