"""Corrections of one data source apply one after the other; ingestion of it does not wait."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models.domain import CurationAction
from app.services import correction_service
from app.services.correction_service import CorrectionService
from app.services.curation import reversal_targets
from app.services.curation_target_identity import SourceCell
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep
from tests.test_curation_reprocess import _ctx, _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, seen_channel


def _edit(session: Session, cell: SourceCell, seen: dict, value: float) -> CurationAction:
    return CorrectionService(session, workspace_id=INGEST_WORKSPACE_ID).edit_value(
        cell,
        ctx=_ctx(),
        reason="Transcription fix",
        value_numeric=value,
        measurement_type_id=UUID(seen["measurement_type_id"]),
        unit=seen["unit"],
    )


def _attempt(session: Session, cell: SourceCell, seen: dict, value: float) -> str:
    """Try the edit without committing it; name the lock error that stopped it, if any."""
    session.execute(text("SET LOCAL lock_timeout = '500ms'"))
    try:
        _edit(session, cell, seen, value)
    except OperationalError as exc:
        return type(exc.orig).__name__
    finally:
        session.rollback()
    return "applied"


@pytest.mark.integration
def test_an_edit_waits_for_another_correction_of_its_source_and_reads_its_value(
    guarded_database, client, monkeypatch, tmp_path: Path
):
    source_id = _upload_and_ingest(client, monkeypatch, tmp_path)["data_source_id"]
    cell = SourceCell(UUID(source_id), GLUCOSE, 0)
    seen = seen_channel(source_id, GLUCOSE)
    engine = create_engine(guarded_database.database_url)
    try:
        with PostgresSessionBarrier(
            engine,
            session_names=("first", "second"),
            steps=(
                SessionStep("second", "edit-while-the-first-holds-the-source"),
                SessionStep("second", "edit-after-the-first-commits"),
            ),
        ) as barrier:
            outcomes: list[str] = []
            read_points = correction_service.read_points

            def hold_the_source_while_the_second_edits(db, workspace_id, cells):
                if not outcomes:
                    outcomes.append("pending")
                    outcomes[0] = barrier.step(
                        "second",
                        "edit-while-the-first-holds-the-source",
                        lambda second: _attempt(second, cell, seen, 15.0),
                    )
                return read_points(db, workspace_id, cells)

            monkeypatch.setattr(
                correction_service, "read_points", hold_the_source_while_the_second_edits
            )
            _edit(barrier.session("first"), cell, seen, 14.0)
            barrier.session("first").commit()

            def edit_and_commit(second: Session) -> dict:
                action = _edit(second, cell, seen, 15.0)
                second.commit()
                return action.before_state

            before_state = barrier.step(
                "second", "edit-after-the-first-commits", edit_and_commit
            )

        assert outcomes == ["LockNotAvailable"]
        assert [snapshot["value_numeric"] for snapshot in before_state["measurements"]] == [14.0]
    finally:
        engine.dispose()


def _write_generation(session: Session, source_id: str) -> str:
    """Take the lock on the source that the measurements lineage trigger takes."""
    session.execute(text("SET LOCAL lock_timeout = '500ms'"))
    try:
        session.execute(
            text("SELECT 1 FROM data_sources WHERE id = :id FOR SHARE"), {"id": source_id}
        )
    except OperationalError as exc:
        return type(exc.orig).__name__
    finally:
        session.rollback()
    return "written"


@pytest.mark.integration
def test_a_reprocess_writing_the_source_is_not_held_back_by_a_correction(
    guarded_database, client, monkeypatch, tmp_path: Path
):
    source_id = _upload_and_ingest(client, monkeypatch, tmp_path)["data_source_id"]
    cell = SourceCell(UUID(source_id), GLUCOSE, 0)
    engine = create_engine(guarded_database.database_url)
    try:
        with PostgresSessionBarrier(
            engine,
            session_names=("correction", "reprocess"),
            steps=(SessionStep("reprocess", "write-while-the-correction-holds-it"),),
        ) as barrier:
            outcomes: list[str] = []
            read_points = correction_service.read_points

            def hold_the_source_while_a_reprocess_writes_it(db, workspace_id, cells):
                if not outcomes:
                    outcomes.append("pending")
                    outcomes[0] = barrier.step(
                        "reprocess",
                        "write-while-the-correction-holds-it",
                        lambda reprocess: _write_generation(reprocess, source_id),
                    )
                return read_points(db, workspace_id, cells)

            monkeypatch.setattr(
                correction_service, "read_points", hold_the_source_while_a_reprocess_writes_it
            )
            _edit(barrier.session("correction"), cell, seen_channel(source_id, GLUCOSE), 14.0)
            barrier.session("correction").rollback()

        assert outcomes == ["written"]
    finally:
        engine.dispose()


def _reference_action(session: Session, action_id: UUID) -> str:
    """Take the lock on the action that a reprocess's foreign keys to it take."""
    session.execute(text("SET LOCAL lock_timeout = '500ms'"))
    try:
        session.execute(
            text("SELECT 1 FROM curation_actions WHERE id = :id FOR KEY SHARE"),
            {"id": action_id},
        )
    except OperationalError as exc:
        return type(exc.orig).__name__
    finally:
        session.rollback()
    return "referenced"


@pytest.mark.integration
def test_a_reprocess_replaying_an_action_is_not_held_back_by_its_reversal(
    guarded_database, client, monkeypatch, tmp_path: Path
):
    source_id = _upload_and_ingest(client, monkeypatch, tmp_path)["data_source_id"]
    cell = SourceCell(UUID(source_id), GLUCOSE, 0)
    engine = create_engine(guarded_database.database_url)
    try:
        with PostgresSessionBarrier(
            engine,
            session_names=("reversal", "reprocess"),
            steps=(SessionStep("reprocess", "reference-while-the-reversal-holds-it"),),
        ) as barrier:
            reversal = barrier.session("reversal")
            action = _edit(reversal, cell, seen_channel(source_id, GLUCOSE), 14.0)
            reversal.commit()
            outcomes: list[str] = []
            lock_cell_sources = reversal_targets.lock_cell_sources

            def reference_the_action_before_the_sources(db, workspace_id, cells):
                outcomes.append(
                    barrier.step(
                        "reprocess",
                        "reference-while-the-reversal-holds-it",
                        lambda reprocess: _reference_action(reprocess, action.id),
                    )
                )
                return lock_cell_sources(db, workspace_id, cells)

            monkeypatch.setattr(
                reversal_targets, "lock_cell_sources", reference_the_action_before_the_sources
            )
            CorrectionService(reversal, workspace_id=INGEST_WORKSPACE_ID).reverse_action(
                action.id, ctx=_ctx(), reason="Undo"
            )
            reversal.rollback()

        assert outcomes == ["referenced"]
    finally:
        engine.dispose()
