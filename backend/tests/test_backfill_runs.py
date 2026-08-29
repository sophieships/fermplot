"""Tests for backfill_runs script helpers."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from unittest.mock import MagicMock

from app.models.domain import DataSource, Run, UploadedFile
from scripts.backfill_runs import backfill_file, create_run_for_file, update_measurements_for_run


def test_create_run_sets_source_metadata():
    """Should store backfill marker in source_metadata."""
    session = MagicMock()
    added = []

    def add(obj):
        added.append(obj)

    def flush():
        for obj in added:
            if isinstance(obj, (Run, DataSource)) and obj.id is None:
                obj.id = uuid4()

    session.add.side_effect = add
    session.flush.side_effect = flush

    uploaded = UploadedFile(
        filename="legacy.csv",
        file_size=123,
        upload_metadata={"timezone": "UTC"},
    )
    uploaded.id = uuid4()
    uploaded.created_at = datetime.now(timezone.utc)
    workspace_id = uuid4()

    run, data_source = create_run_for_file(
        session,
        uploaded,
        workspace_id,
        dry_run=False,
    )

    assert run is not None
    assert data_source is not None
    assert run.workspace_id == workspace_id
    assert uploaded.workspace_id == workspace_id
    assert data_source.workspace_id == workspace_id
    assert data_source.source_metadata == {"backfilled": True}


def test_update_measurements_uses_batch_ids():
    """Should update measurements using ID batches (no UPDATE LIMIT)."""
    session = MagicMock()
    query = MagicMock()
    query.filter.return_value = query
    query.count.return_value = 2
    session.query.return_value = query

    executed = []
    select_calls = {"count": 0}

    def execute(stmt, params=None):
        sql = str(stmt)
        executed.append(sql)
        if "SELECT id" in sql:
            select_calls["count"] += 1
            if select_calls["count"] == 1:
                return SimpleNamespace(fetchall=lambda: [(uuid4(),), (uuid4(),)])
            return SimpleNamespace(fetchall=lambda: [])
        return None

    session.execute.side_effect = execute

    updated = update_measurements_for_run(
        session=session,
        file_id=uuid4(),
        run_id=uuid4(),
        workspace_id=uuid4(),
        dry_run=False,
    )

    assert updated == 2
    assert any("WHERE id = ANY" in sql for sql in executed)
    assert not any("UPDATE measurements" in sql and "LIMIT" in sql for sql in executed)
    session.commit.assert_not_called()


def test_backfill_file_commits_assignment_and_one_revision_together(monkeypatch):
    """One file/run remains a single transaction even when measurement work is batched."""
    session = MagicMock()
    workspace_id = uuid4()
    run = Run(id=uuid4(), workspace_id=workspace_id, name="legacy")
    uploaded = UploadedFile(id=uuid4(), workspace_id=workspace_id, filename="legacy.csv")
    bump_calls = []
    monkeypatch.setattr(
        "scripts.backfill_runs.create_run_for_file",
        lambda *args, **kwargs: (run, MagicMock()),
    )
    monkeypatch.setattr(
        "scripts.backfill_runs.update_measurements_for_run",
        lambda *args, **kwargs: 250,
    )
    monkeypatch.setattr(
        "scripts.backfill_runs.bump_run_data_revisions",
        lambda db, *, workspace_id, run_ids: bump_calls.append(
            (workspace_id, list(run_ids))
        ),
    )

    assert backfill_file(session, uploaded, workspace_id) == 250
    assert bump_calls == [(workspace_id, [run.id])]
    session.commit.assert_called_once_with()
