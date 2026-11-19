"""Tests for backfill_temporal_boundaries script helpers."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, Run, Workspace
from scripts import backfill_temporal_boundaries as backfill
from scripts.backfill_temporal_boundaries import backfill_run_temporal_boundaries


def test_backfill_temporal_boundaries_is_idempotent():
    run = Run(name="Run 1")
    run.id = uuid4()
    run.origin_ts_utc = datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc)
    run.origin_kind = "derived"

    session = MagicMock()
    session.execute.return_value.all.return_value = [
        SimpleNamespace(id=uuid4(), last_time_hours=3.0, time_source="export", stamped=True)
    ]
    session.execute.return_value.scalar_one.return_value = datetime(
        2025, 1, 1, 10, 0, tzinfo=timezone.utc
    )

    updated = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated is True
    assert run.run_start_ts_utc == datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc)
    assert run.run_end_ts_utc == datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
    session.flush.assert_called_once()

    session.execute.reset_mock()
    session.flush.reset_mock()

    updated_again = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated_again is False
    session.flush.assert_not_called()


@pytest.mark.integration
@pytest.mark.parametrize("failure_point", ["assignment", "flush", "constraint"])
def test_backfill_isolates_failed_run_and_resumes(guarded_database, monkeypatch, failure_point):
    engine = create_engine(guarded_database.migration_database_url)
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    workspace_id = uuid4()
    run_ids = [uuid4(), uuid4()]
    try:
        with Session(engine) as session:
            session.add(Workspace(id=workspace_id, slug=f"backfill-{workspace_id}", name="Backfill"))
            session.flush()
            session.add_all([Run(id=run_id, workspace_id=workspace_id, name="Run", origin_ts_utc=origin,
                                 origin_kind="derived") for run_id in run_ids])
            session.commit()

        refresh = backfill.refresh_run_temporal_boundaries

        def fail_first(session, run, **kwargs):
            result = refresh(session, run, **kwargs)
            if run.id == run_ids[0]:
                if failure_point == "assignment":
                    raise RuntimeError("after assignment")
                if failure_point == "constraint":
                    run.name = None
                    session.flush()
                if failure_point == "flush":
                    session.execute(text("SELECT 1 / 0"))
            return result

        monkeypatch.setattr(backfill, "refresh_run_temporal_boundaries", fail_first)
        with Session(engine) as session:
            assert backfill.backfill_runs(session, workspace_id, run_ids) == (1, 1)
        with Session(engine) as session:
            first, second = [session.get(Run, run_id) for run_id in run_ids]
            assert first.run_start_ts_utc is None
            assert first.run_end_ts_utc is None
            assert first.data_revision == 0
            assert second.run_start_ts_utc == origin
            assert second.run_end_ts_utc == origin
            assert second.data_revision == 1
            outcomes = session.query(AuditLog).filter(AuditLog.workspace_id == workspace_id).all()
            assert [(row.target_id, row.after_json["status"]) for row in outcomes] == [
                (str(run_ids[0]), "failed"), (str(run_ids[1]), "updated"),
            ]

        monkeypatch.setattr(backfill, "refresh_run_temporal_boundaries", refresh)
        with Session(engine) as session:
            missing = backfill.find_runs_missing_temporal_boundaries(session, workspace_id)
            assert [run.id for run in missing] == run_ids[:1]
            assert backfill.backfill_runs(session, workspace_id, [run.id for run in missing]) == (1, 0)
            assert backfill.backfill_runs(session, workspace_id, run_ids) == (0, 0)
        with Session(engine) as session:
            assert [session.get(Run, run_id).data_revision for run_id in run_ids] == [1, 1]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_backfill_dry_run_emits_no_writes_or_ledger(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    workspace_id, run_id = uuid4(), uuid4()
    try:
        with Session(engine) as session:
            session.add(Workspace(id=workspace_id, slug=f"dry-{workspace_id}", name="Dry run"))
            session.flush()
            session.add(Run(id=run_id, workspace_id=workspace_id, name="Run",
                            origin_ts_utc=datetime(2025, 1, 1, tzinfo=timezone.utc), origin_kind="derived"))
            session.commit()
        statements = []
        event.listen(engine, "before_cursor_execute", lambda conn, cursor, statement, *args: statements.append(statement))
        with Session(engine) as session:
            assert backfill.backfill_runs(session, workspace_id, [run_id], dry_run=True) == (1, 0)
        assert not any(statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for statement in statements)
        with Session(engine) as session:
            run = session.get(Run, run_id)
            assert run.run_start_ts_utc is None
            assert run.data_revision == 0
            assert session.query(AuditLog).filter(AuditLog.workspace_id == workspace_id).count() == 0
    finally:
        engine.dispose()
