"""A corpus load rerun starts each item clean, and the next load takes over a crashed ledger."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.db.corpus.loader import load_corpus, read_manifest
from app.db.corpus.workspace_lock import workspace_lock_key
from app.models.domain import CorpusLoad, CorpusLoadItem, Run

from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace

pytestmark = pytest.mark.integration

EARLIER = datetime(2026, 1, 1, tzinfo=timezone.utc)
LIVE = stuck_states.LiveRuntime(uuid4(), 4026532001)


class LoaderCrashed(Exception):
    """Stands in for a loader process that dies mid-load."""


@pytest.fixture
def database(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()


def _load(db, manifest_path, workspace, tmp_path, **options):
    return load_corpus(
        db,
        manifest_path,
        workspace=workspace,
        actor="ledger-test",
        storage_root=tmp_path / "retained",
        **options,
    )


def _fail_before_commit(stage: str, key: str) -> None:
    if stage == "before_entry_commit":
        raise RuntimeError(f"simulated failure for {key}")


def _completion(item: CorpusLoadItem):
    return item.status, item.disposition, item.run_id, item.completed_at


def _stale_item(db, workspace, manifest_path, *, status, run_id=None):
    entry = read_manifest(manifest_path)[0]
    ledger = CorpusLoad(
        workspace_id=workspace.id,
        corpus_name=entry["corpus_name"],
        corpus_fingerprint=entry["corpus_fingerprint"],
        manifest_schema_version=entry["manifest_schema_version"],
        generator_revision=entry["generator_revision"],
        expected_run_count=1,
        expected_measurement_count=entry["expected_measurement_count"],
        actor_label="ledger-test",
        status="failed",
    )
    db.add(ledger)
    db.flush()
    item = CorpusLoadItem(
        workspace_id=workspace.id,
        corpus_load_id=ledger.id,
        corpus_run_key=entry["corpus_run_key"],
        entry_fingerprint=entry["entry_fingerprint"],
        csv_sha256=entry["csv_sha256"],
        truth_sha256=entry["truth_sha256"],
        status=status,
        disposition="created",
        run_id=run_id,
        attempt_count=1,
        started_at=EARLIER,
        completed_at=EARLIER,
    )
    db.add(item)
    db.commit()
    return item


def test_a_failed_rerun_of_a_failed_item_keeps_no_field_from_the_earlier_attempt(
    database, tmp_path
):
    workspace = _seed_workspace(database, "ledger-failed-rerun")
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    item = _stale_item(database, workspace, manifest_path, status="failed")

    summary = _load(database, manifest_path, workspace, tmp_path, fault_hook=_fail_before_commit)

    assert summary.failed == 1
    database.refresh(item)
    assert _completion(item) == ("failed", None, None, None)
    assert item.attempt_count == 2
    assert item.started_at > EARLIER
    assert "simulated failure" in item.error_message


def test_a_completed_item_whose_run_fails_adoption_keeps_no_completion_field(
    database, tmp_path
):
    workspace = _seed_workspace(database, "ledger-failed-adoption")
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entry = read_manifest(manifest_path)[0]
    run = Run(
        workspace_id=workspace.id,
        name=entry["run_name"],
        status="completed",
        timezone="UTC",
        run_metadata={"corpus_run_key": entry["corpus_run_key"]},
    )
    database.add(run)
    database.flush()
    item = _stale_item(database, workspace, manifest_path, status="completed", run_id=run.id)

    summary = _load(database, manifest_path, workspace, tmp_path)

    assert summary.failed == 1
    database.refresh(item)
    assert _completion(item) == ("failed", None, None, None)
    assert "changed CSV checksum" in item.error_message


def _corpus_load_rows(database_url):
    report = stuck_states.stuck_states(database_url, LIVE)
    return report["counts"]["corpus_load"], [
        row for row in report["rows"] if row["machine"] == "corpus_load"
    ]


def test_the_next_load_takes_over_a_ledger_left_running_by_a_crashed_loader(
    database, guarded_database, tmp_path
):
    workspace = _seed_workspace(database, "ledger-crashed")
    manifest_path = _one_entry_manifest(tmp_path / "corpus")

    def crash(stage: str, key: str) -> None:
        if stage == "before_entry":
            raise LoaderCrashed(key)

    with pytest.raises(LoaderCrashed):
        _load(database, manifest_path, workspace, tmp_path, fault_hook=crash)
    database.rollback()
    ledger = database.query(CorpusLoad).one()
    assert ledger.status == "running"

    count, rows = _corpus_load_rows(guarded_database.database_url)
    assert count == 1
    assert [(row["stuck"], row["corpus_load_id"], row["workspace_id"]) for row in rows] == [
        ("owner_absent", str(ledger.id), str(workspace.id))
    ]

    with Session(database.get_bind()) as holder:
        holder.execute(select(func.pg_advisory_lock(workspace_lock_key(workspace.id))))
        assert _corpus_load_rows(guarded_database.database_url) == (0, [])
        holder.execute(select(func.pg_advisory_unlock(workspace_lock_key(workspace.id))))

    summary = _load(database, manifest_path, workspace, tmp_path)

    assert summary.created == 1
    assert any("took over" in warning for warning in summary.warnings)
    database.refresh(ledger)
    assert ledger.status == "completed"
    assert ledger.completed_at is not None
    assert database.query(CorpusLoadItem).one().status == "completed"
    assert _corpus_load_rows(guarded_database.database_url) == (0, [])


def test_a_restarted_ledger_drops_its_earlier_completion_time(database, tmp_path):
    workspace = _seed_workspace(database, "ledger-restart")
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    item = _stale_item(database, workspace, manifest_path, status="failed")
    ledger = database.get(CorpusLoad, item.corpus_load_id)
    ledger.status = "completed"
    ledger.completed_at = EARLIER
    database.commit()

    _load(database, manifest_path, workspace, tmp_path, fault_hook=_fail_before_commit)

    database.refresh(ledger)
    assert (ledger.status, ledger.completed_at) == ("failed", None)


def test_a_limited_load_ends_its_ledger_limited_and_the_next_full_load_completes_it(
    database, guarded_database, tmp_path
):
    workspace = _seed_workspace(database, "ledger-limited")
    manifest_path = _one_entry_manifest(tmp_path / "corpus")

    limited = _load(database, manifest_path, workspace, tmp_path, limit=0)

    assert limited.created == 0
    ledger = database.query(CorpusLoad).one()
    assert (ledger.status, ledger.completed_at) == ("limited", None)
    assert _corpus_load_rows(guarded_database.database_url) == (0, [])

    summary = _load(database, manifest_path, workspace, tmp_path)

    assert summary.created == 1
    assert not any("took over" in warning for warning in summary.warnings)
    database.refresh(ledger)
    assert ledger.status == "completed"
    assert ledger.completed_at is not None
    assert database.query(CorpusLoadItem).one().status == "completed"
