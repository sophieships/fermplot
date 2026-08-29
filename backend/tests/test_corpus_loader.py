"""Acceptance tests for resumable synthetic corpus loading."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event as sqlalchemy_event
from sqlalchemy.orm import Session, sessionmaker

from app.db.corpus.fingerprint import (
    entry_fingerprint as _entry_fingerprint,
    manifest_fingerprint_payload as _manifest_fingerprint_payload,
    sha256_json as _sha256_json,
)
from app.db.corpus.loader import _validate_artifacts, corpus_timeline, load_corpus
from app.db.corpus.loader import read_manifest as _read_manifest
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CorpusLoad,
    CorpusLoadItem,
    AssayResult,
    DataSource,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.upload_storage import resolve_upload_path

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


def _session_factory():
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine), engine


def _seed_workspace(db: Session, slug: str = "corpus-loader") -> Workspace:
    seed_metrics(db)
    workspace = Workspace(slug=slug, name=slug.replace("-", " ").title(), status="active")
    db.add(workspace)
    db.commit()
    return workspace


def _one_entry_manifest(
    tmp_path: Path,
    *,
    corpus_name: str = "acceptance-corpus",
    mutate_csv: bool = False,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    source_entry = json.loads((PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()[0])
    csv_source = PREVIEW_DIR / source_entry["csv_path"]
    truth_source = PREVIEW_DIR / source_entry["truth_path"]
    csv_path = tmp_path / csv_source.name
    truth_path = tmp_path / truth_source.name
    csv_path.write_bytes(csv_source.read_bytes())
    truth_path.write_bytes(truth_source.read_bytes())
    if mutate_csv:
        csv_path.write_bytes(csv_path.read_bytes() + b"\n")

    entry = dict(source_entry)
    entry.update(
        corpus_name=corpus_name,
        campaign=corpus_name,
        expected_run_count=1,
        csv_path=csv_path.name,
        truth_path=truth_path.name,
        csv_sha256=hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        truth_sha256=hashlib.sha256(truth_path.read_bytes()).hexdigest(),
        corpus_fingerprint="0" * 64,
        entry_fingerprint="0" * 64,
    )
    manifest = SyntheticRunManifest.model_validate(entry)
    manifest = manifest.model_copy(update={"entry_fingerprint": _entry_fingerprint(manifest)})
    corpus_fingerprint = _sha256_json([_manifest_fingerprint_payload(manifest)])
    manifest = manifest.model_copy(update={"corpus_fingerprint": corpus_fingerprint})
    path = tmp_path / "manifest.jsonl"
    path.write_text(manifest.model_dump_json() + "\n")
    return path


def test_manifest_measurement_inventory_is_exact(tmp_path):
    """Declared source-observation counts are validated before any load."""
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entries = _read_manifest(manifest_path)
    entries[0]["expected_measurement_count"] = 1

    with pytest.raises(ValueError, match="measurement inventory mismatch"):
        _validate_artifacts(manifest_path.parent, entries)


def test_manifest_recomputes_each_entry_fingerprint(tmp_path):
    """A recomputed outer fingerprint cannot conceal a forged entry identity."""
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entry = json.loads(manifest_path.read_text())
    entry["program"] = "forged-program"
    model = SyntheticRunManifest.model_validate(entry)
    entry["corpus_fingerprint"] = _sha256_json([_manifest_fingerprint_payload(model)])
    manifest_path.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValueError, match="entry fingerprint mismatch"):
        _read_manifest(manifest_path)


@pytest.mark.integration
def test_dry_run_is_read_only(requires_postgres, tmp_path):
    """Dry-run validates inputs without creating ledgers, runs, or files."""
    session_factory, engine = _session_factory()
    db = session_factory()
    storage_root = tmp_path / "retained"
    try:
        workspace = _seed_workspace(db, "dry-run")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")

        summary = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            dry_run=True,
            storage_root=storage_root,
        )

        assert summary.expected == 1
        assert summary.created == summary.adopted == summary.skipped == summary.failed == 0
        assert db.query(CorpusLoad).count() == 0
        assert db.query(CorpusLoadItem).count() == 0
        assert db.query(Run).count() == 0
        assert db.query(DataSource).count() == 0
        assert db.query(UploadedFile).count() == 0
        assert not storage_root.exists()
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_failure_before_commit_rolls_back_and_retry_creates_once(
    requires_postgres,
    tmp_path,
):
    """A pre-commit failure leaves no partial run and remains resumable."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "before-commit")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        orphan_id = uuid4()
        orphan_dir = tmp_path / "retained" / str(orphan_id)
        orphan_dir.mkdir(parents=True)
        (orphan_dir / ".fermplot-source.json").write_text(
            json.dumps(
                {
                    "data_source_id": str(orphan_id),
                    "workspace_id": str(workspace.id),
                }
            )
        )

        def fail_before_commit(stage: str, key: str) -> None:
            if stage == "before_entry_commit":
                raise RuntimeError(f"simulated failure for {key}")

        failed = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            fault_hook=fail_before_commit,
            storage_root=tmp_path / "retained",
        )

        assert failed.failed == 1
        assert failed.created == 0
        assert db.query(Run).count() == 0
        assert not orphan_dir.exists()
        assert list((tmp_path / "retained").glob("*/.fermplot-source.json")) == []
        item = db.query(CorpusLoadItem).one()
        assert item.status == "failed"
        assert item.attempt_count == 1

        retried = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        assert retried.created == 1
        assert db.query(Run).count() == 1
        assert db.query(Run).one().data_revision == 1
        assert len(list((tmp_path / "retained").glob("*/.fermplot-source.json"))) == 1
        db.refresh(item)
        assert item.status == "completed"
        assert item.attempt_count == 2
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_failure_after_commit_resumes_without_duplicate(requires_postgres, tmp_path):
    """A process crash after commit is recovered from the durable ledger."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "after-commit")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")

        def fail_after_commit(stage: str, key: str) -> None:
            if stage == "after_entry_commit":
                raise RuntimeError(f"simulated crash for {key}")

        with pytest.raises(RuntimeError, match="simulated crash"):
            load_corpus(
                db,
                manifest_path,
                workspace=workspace,
                actor="acceptance-test",
                fault_hook=fail_after_commit,
                storage_root=tmp_path / "retained",
            )

        assert db.query(Run).count() == 1
        assert db.query(Run).one().data_revision == 1
        assert db.query(CorpusLoadItem).one().status == "completed"

        retried = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        assert retried.skipped == 1
        assert db.query(Run).count() == 1

        source = db.query(DataSource).one()
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        assert uploaded is not None
        retained_csv = resolve_upload_path(
            uploaded.file_path,
            storage_root=tmp_path / "retained",
        )
        retained_csv.unlink()
        repaired = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )
        assert repaired.skipped == 1
        assert retained_csv.is_file()
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("first_name", "second_name"),
    [("preview", "full"), ("full", "preview")],
)
def test_second_corpus_adopts_matching_stable_key(
    requires_postgres,
    tmp_path,
    first_name,
    second_name,
):
    """Preview/full overlap adopts an identical run instead of duplicating it."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, f"adoption-{first_name}")
        first_manifest = _one_entry_manifest(
            tmp_path / first_name,
            corpus_name=first_name,
        )
        second_manifest = _one_entry_manifest(
            tmp_path / second_name,
            corpus_name=second_name,
        )

        first = load_corpus(
            db,
            first_manifest,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )
        second = load_corpus(
            db,
            second_manifest,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        assert first.created == 1
        assert second.adopted == 1
        assert db.query(Run).count() == 1
        assert db.query(CorpusLoad).count() == 2
        assert {item.disposition for item in db.query(CorpusLoadItem).all()} == {
            "created",
            "adopted",
        }
        run = db.query(Run).one()
        assert run.run_metadata["corpus_name"] == first_name
        assert run.data_revision == 1
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_changed_artifact_under_stable_key_is_rejected(requires_postgres, tmp_path):
    """A stable key cannot silently adopt changed source bytes."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "checksum-conflict")
        original = _one_entry_manifest(tmp_path / "original", corpus_name="original")
        changed = _one_entry_manifest(
            tmp_path / "changed",
            corpus_name="changed",
            mutate_csv=True,
        )
        load_corpus(
            db,
            original,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        conflict = load_corpus(
            db,
            changed,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        assert conflict.failed == 1
        assert "changed CSV checksum" in conflict.errors[0]
        assert db.query(Run).count() == 1
        assert db.query(DataSource).count() == 1
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_same_corpus_name_rejects_changed_fingerprint(requires_postgres, tmp_path):
    """A canonical corpus name is permanently bound to one fingerprint."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "fingerprint-conflict")
        original = _one_entry_manifest(tmp_path / "original")
        changed = _one_entry_manifest(tmp_path / "changed", mutate_csv=True)
        load_corpus(
            db,
            original,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )

        with pytest.raises(RuntimeError, match="different fingerprint"):
            load_corpus(
                db,
                changed,
                workspace=workspace,
                actor="acceptance-test",
                storage_root=tmp_path / "retained",
            )

        assert db.query(Run).count() == 1
        assert db.query(CorpusLoad).count() == 1
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("cross_corpus", [False, True])
def test_concurrent_loaders_serialize_and_create_once(
    requires_postgres,
    tmp_path,
    cross_corpus,
):
    """Workspace/corpus advisory locking prevents duplicate concurrent loads."""
    session_factory, engine = _session_factory()
    setup_db = session_factory()
    workspace = _seed_workspace(setup_db, "concurrent")
    workspace_id = workspace.id
    setup_db.close()
    first_manifest = _one_entry_manifest(tmp_path / "first", corpus_name="first")
    second_manifest = (
        _one_entry_manifest(tmp_path / "second", corpus_name="second")
        if cross_corpus
        else first_manifest
    )
    first_at_commit = Event()
    release_first = Event()
    results = []
    errors = []

    def run_loader(manifest_path: Path, *, pause: bool) -> None:
        db = session_factory()
        try:
            target_workspace = db.get(Workspace, workspace_id)
            assert target_workspace is not None

            def pause_before_commit(stage: str, key: str) -> None:
                if pause and stage == "before_entry_commit":
                    first_at_commit.set()
                    if not release_first.wait(timeout=10):
                        raise RuntimeError(f"timed out while pausing {key}")

            results.append(
                load_corpus(
                    db,
                    manifest_path,
                    workspace=target_workspace,
                    actor="acceptance-test",
                    fault_hook=pause_before_commit,
                    storage_root=tmp_path / "retained",
                )
            )
        except Exception as exc:  # pragma: no cover - asserted through errors
            errors.append(exc)
        finally:
            db.close()

    first = Thread(
        target=run_loader,
        args=(first_manifest,),
        kwargs={"pause": True},
        daemon=True,
    )
    second = Thread(
        target=run_loader,
        args=(second_manifest,),
        kwargs={"pause": False},
        daemon=True,
    )
    first.start()
    assert first_at_commit.wait(timeout=60)
    second.start()
    release_first.set()
    first.join(timeout=15)
    second.join(timeout=15)

    verify_db = session_factory()
    try:
        assert not first.is_alive()
        assert not second.is_alive()
        assert errors == []
        assert len(results) == 2
        assert sum(result.created for result in results) == 1
        assert sum(result.adopted for result in results) == int(cross_corpus)
        assert sum(result.skipped for result in results) == int(not cross_corpus)
        assert verify_db.query(Run).count() == 1
        assert verify_db.query(CorpusLoadItem).count() == (2 if cross_corpus else 1)
    finally:
        verify_db.close()
        engine.dispose()


@pytest.mark.integration
def test_run_delete_nulls_ledger_link_and_resumes(requires_postgres, tmp_path):
    """Deleting a run clears only item.run_id and leaves the ledger resumable."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "deleted-run-resume")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        entry = _read_manifest(manifest_path)[0]
        run = Run(
            workspace_id=workspace.id,
            name=entry["run_name"],
            status="completed",
            timezone="UTC",
            run_metadata={"corpus_run_key": entry["corpus_run_key"]},
        )
        ledger = CorpusLoad(
            workspace_id=workspace.id,
            corpus_name=entry["corpus_name"],
            corpus_fingerprint=entry["corpus_fingerprint"],
            manifest_schema_version=entry["manifest_schema_version"],
            generator_revision=entry["generator_revision"],
            expected_run_count=1,
            expected_measurement_count=entry["expected_measurement_count"],
            actor_label="acceptance-test",
            status="completed",
        )
        db.add_all([run, ledger])
        db.flush()
        item = CorpusLoadItem(
            workspace_id=workspace.id,
            corpus_load_id=ledger.id,
            corpus_run_key=entry["corpus_run_key"],
            entry_fingerprint=entry["entry_fingerprint"],
            csv_sha256=entry["csv_sha256"],
            truth_sha256=entry["truth_sha256"],
            status="completed",
            disposition="created",
            run_id=run.id,
        )
        db.add(item)
        db.commit()

        db.delete(run)
        db.commit()
        db.refresh(item)
        assert item.run_id is None
        assert item.workspace_id == workspace.id

        resumed = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=tmp_path / "retained",
        )
        assert resumed.created == 1
        assert db.query(Run).count() == 1
        db.refresh(item)
        assert item.run_id is not None
        assert item.status == "completed"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_dry_run_fails_closed_on_unresolved_csv_header(
    requires_postgres,
    tmp_path,
):
    """Every CSV measurement must resolve before dry-run approves a corpus."""
    session_factory, engine = _session_factory()
    db = session_factory()
    storage_root = tmp_path / "retained"
    try:
        workspace = _seed_workspace(db, "unresolved-preflight")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        do_metric = db.query(MeasurementType).filter(MeasurementType.code == "do").one()
        do_metric.is_active = False
        db.commit()
        metric_count = db.query(MeasurementType).count()

        with pytest.raises(RuntimeError, match=r"DO \(%\)"):
            load_corpus(
                db,
                manifest_path,
                workspace=workspace,
                actor="acceptance-test",
                dry_run=True,
                storage_root=storage_root,
            )

        assert db.query(MeasurementType).count() == metric_count
        assert db.query(CorpusLoad).count() == 0
        assert db.query(CorpusLoadItem).count() == 0
        assert db.query(Run).count() == 0
        assert not storage_root.exists()
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_dry_run_rejects_non_active_or_unpersisted_workspace(
    requires_postgres,
    tmp_path,
):
    """Target validation is read-only and fails closed before loading."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        seed_metrics(db)
        archived = Workspace(
            slug="archived-loader-target",
            name="Archived Loader Target",
            status="archived",
        )
        db.add(archived)
        db.commit()
        manifest_path = _one_entry_manifest(tmp_path / "corpus")

        with pytest.raises(ValueError, match="is not active"):
            load_corpus(
                db,
                manifest_path,
                workspace=archived,
                actor="acceptance-test",
                dry_run=True,
            )
        with pytest.raises(ValueError, match="is not persisted"):
            load_corpus(
                db,
                manifest_path,
                workspace=Workspace(
                    slug="transient-loader-target",
                    name="Transient Loader Target",
                    status="active",
                ),
                actor="acceptance-test",
                dry_run=True,
            )
        assert db.query(CorpusLoad).count() == 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_retained_source_reprocesses_after_generated_artifacts_are_deleted(
    requires_postgres,
    tmp_path,
):
    """Reprocessing depends on retained upload storage, not generator output."""
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "retained-reprocess")
        manifest_path = _one_entry_manifest(tmp_path / "generated")
        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
        )
        assert result.created == 1
        source = db.query(DataSource).one()
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        assert uploaded is not None
        retained_csv = resolve_upload_path(uploaded.file_path)
        assert retained_csv.is_file()

        shutil.rmtree(manifest_path.parent)
        job = IngestionPipeline(db).reprocess(
            str(source.id),
            actor="acceptance-test",
        )

        assert job.status == "completed"
        assert retained_csv.is_file()
        assert db.query(Run).count() == 1
        assert db.query(DataSource).count() == 1
    finally:
        db.close()
        engine.dispose()


def test_corpus_timeline_ends_the_history_at_the_load_anchor():
    """The last run of a corpus finishes at the anchor, never in the future."""
    anchor = datetime(2026, 8, 24, 9, 0, tzinfo=timezone.utc)
    entries = [
        {"run_start_day": 0, "phases": [{"end_time_hours": 48.0}], "events": []},
        {
            "run_start_day": 30,
            "phases": [{"end_time_hours": 336.0}],
            "events": [{"time_hours": 336.0}],
        },
    ]

    timeline = corpus_timeline(entries, anchor)

    last_start = timeline.run_start(entries[1])
    assert last_start + timedelta(hours=336.0) == anchor
    assert timeline.run_start(entries[0]) == last_start - timedelta(days=30)


@pytest.mark.integration
def test_loaded_run_carries_absolute_timestamps(requires_postgres, tmp_path):
    """Every measurement, event and phase is anchored to the run's own start."""
    session_factory, engine = _session_factory()
    db = session_factory()
    insert_counts: Counter[str] = Counter()

    def record_insert(_conn, _cursor, statement, _parameters, _context, _executemany):
        normalized = statement.lstrip().lower()
        for table_name in (
            "measurements_raw",
            "measurements_normalized",
            "measurements",
            "samples",
            "assay_results",
            "run_events",
            "process_phases",
        ):
            if normalized.startswith(f"insert into {table_name}"):
                insert_counts[table_name] += 1
                break

    try:
        workspace = _seed_workspace(db, "absolute-timestamps")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        entry = _read_manifest(manifest_path)[0]
        sqlalchemy_event.listen(engine, "before_cursor_execute", record_insert)

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
        )

        assert result.created == 1, result.errors
        run = db.query(Run).one()
        assert run.run_start_ts_utc is not None
        assert run.run_end_ts_utc is not None
        # A completed corpus run may not be dated into the future.
        assert run.run_end_ts_utc <= datetime.now(timezone.utc)

        measurements = db.query(Measurement).filter(Measurement.run_id == run.id).all()
        assert measurements
        for measurement in measurements:
            assert measurement.ts_utc == run.run_start_ts_utc + timedelta(
                hours=measurement.time_hours
            )

        events = db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        assert len(events) == len(entry["events"])
        for event in events:
            assert run.run_start_ts_utc <= event.event_ts_utc <= run.run_end_ts_utc

        phases = db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
        assert len(phases) == len(entry["phases"])
        for phase in phases:
            assert phase.start_ts_utc == run.run_start_ts_utc + timedelta(
                hours=phase.start_time_hours
            )
            assert phase.end_ts_utc == run.run_start_ts_utc + timedelta(hours=phase.end_time_hours)
        feed = next(phase for phase in phases if phase.phase_type == "feed")
        assert feed.end_ts_utc > feed.start_ts_utc

        # Insert statements scale with bounded batches, never with source rows.
        row_counts = {
            "measurements_raw": db.query(MeasurementRaw).count(),
            "measurements_normalized": db.query(MeasurementNormalized).count(),
            "measurements": len(measurements),
            "samples": db.query(Sample).count(),
            "assay_results": db.query(AssayResult).count(),
        }
        for table_name, row_count in row_counts.items():
            assert insert_counts[table_name] <= 8 * math.ceil(row_count / 1_000)
        assert insert_counts["run_events"] <= 1
        assert insert_counts["process_phases"] <= 1
    finally:
        if sqlalchemy_event.contains(engine, "before_cursor_execute", record_insert):
            sqlalchemy_event.remove(engine, "before_cursor_execute", record_insert)
        db.close()
        engine.dispose()
