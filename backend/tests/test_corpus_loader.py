"""Acceptance tests for resumable synthetic corpus loading."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event as sqlalchemy_event
from sqlalchemy.orm import sessionmaker

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.fingerprint import manifest_fingerprint_payload as _manifest_fingerprint_payload
from app.db.corpus.loader import (
    SOURCE_IDENTITY_MARKER,
    _changed_artifacts,
    _remove_orphaned_retained_sources,
    _source_identity,
    _validate_artifacts,
    corpus_timeline,
    load_corpus,
    read_manifest as _read_manifest,
)
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.corpus.workspace_lock import workspace_lock_key
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AssayResult,
    AuditLog,
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    ProcessPhase,
    RetainedStorageCapacity,
    Run,
    RunEvent,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    UploadedFile,
    Workspace,
)
from app.services import retained_storage
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.retained_input_files import install_retained_chunk
from app.services.retained_storage import RetainedStorageError, retained_file_exclusion
from app.services.upload_storage import resolve_upload_path

from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace, _source_kinds
from tests.database_synchronization import wait_for_advisory_lock_waiter


def _session_factory():
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine), engine


def test_manifest_measurement_inventory_is_exact(tmp_path):
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entries = _read_manifest(manifest_path)
    entries[0]["expected_measurement_count"] = 1

    with pytest.raises(ValueError, match="measurement inventory mismatch"):
        _validate_artifacts(manifest_path.parent, entries)


def test_manifest_recomputes_each_entry_fingerprint(tmp_path):
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entry = json.loads(manifest_path.read_text())
    entry["program"] = "forged-program"
    model = SyntheticRunManifest.model_validate(entry)
    entry["corpus_fingerprint"] = canonical_digest([_manifest_fingerprint_payload(model)], ASCII_COMPACT)
    manifest_path.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValueError, match="entry fingerprint mismatch"):
        _read_manifest(manifest_path)


@pytest.mark.parametrize(
    "field", ["corpus_fingerprint", "entry_fingerprint", "csv_sha256", "truth_sha256"]
)
@pytest.mark.parametrize("digest", ["A" * 64, "a" * 63], ids=["uppercase", "63-chars"])
def test_manifest_refuses_a_malformed_sha256(tmp_path, field, digest):
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entry = json.loads(manifest_path.read_text())
    entry[field] = digest
    manifest_path.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValueError, match=field):
        _read_manifest(manifest_path)


@pytest.mark.integration
def test_dry_run_is_read_only(requires_postgres, tmp_path):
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
        run = db.query(Run).one()
        assert (run.status, run.data_revision) == ("completed", 1)
        (move,) = db.query(AuditLog).filter(
            AuditLog.target_type == "run", AuditLog.target_id == str(run.id)
        ).all()
        assert (move.before_json["status"], move.after_json["status"]) == ("draft", "completed")
        assert len(list((tmp_path / "retained").glob("*/.fermplot-source.json"))) == 1
        db.refresh(item)
        assert item.status == "completed"
        assert item.attempt_count == 2
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_failure_after_commit_resumes_without_duplicate(requires_postgres, tmp_path):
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

        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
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
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "checksum-conflict")
        original = _one_entry_manifest(tmp_path / "original", corpus_name="original")
        changed = _one_entry_manifest(
            tmp_path / "changed",
            corpus_name="changed",
            appended_newlines=1,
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
        assert _source_kinds(db) == ["assay", "timeseries"]
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_same_corpus_name_rejects_changed_fingerprint(requires_postgres, tmp_path):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "fingerprint-conflict")
        original = _one_entry_manifest(tmp_path / "original")
        changed = _one_entry_manifest(tmp_path / "changed", appended_newlines=1)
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
                    if not release_first.wait(timeout=60):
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
        except Exception as exc:  # noqa: BLE001 - asserted through errors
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
    observer = session_factory()
    try:
        wait_for_advisory_lock_waiter(observer, workspace_lock_key(workspace_id), timeout=30)
    finally:
        observer.close()
        release_first.set()
        first.join(timeout=15)
        second.join(timeout=15)

    verify_db = session_factory()
    try:
        assert not first.is_alive()
        assert not second.is_alive()
        assert errors == [], "\n".join(
            "".join(traceback.format_exception(error)) for error in errors
        )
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
        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        assert uploaded is not None
        retained_csv = resolve_upload_path(uploaded.file_path)
        assert retained_csv.is_file()

        shutil.rmtree(manifest_path.parent)
        job = IngestionPipeline(db).reprocess(
            str(source.id),
            actor="acceptance-test",
            workspace_id=workspace.id,
        )

        assert job.status == "completed"
        assert retained_csv.is_file()
        assert db.query(Run).count() == 1
        assert _source_kinds(db) == ["assay", "timeseries"]
    finally:
        db.close()
        engine.dispose()


def test_corpus_timeline_ends_the_history_at_the_load_anchor():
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
    session_factory, engine = _session_factory()
    db = session_factory()
    insert_counts: Counter[str] = Counter()

    def record_insert(_conn, _cursor, statement, _parameters, _context, _executemany):
        normalized = statement.lstrip().lower()
        for table_name in (
            "measurements_raw",
            "measurements_normalized",
            "measurements",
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
        assert run.origin_ts_utc == run.run_start_ts_utc
        assert run.origin_kind == "declared"
        assert db.query(DataSource).filter_by(source_kind="timeseries").one().origin_provenance == "relative_frame"
        assert run.run_end_ts_utc is not None
        assert run.run_end_ts_utc <= datetime.now(timezone.utc)

        measurements = db.query(Measurement).filter(Measurement.run_id == run.id).all()
        assert measurements
        for measurement in measurements:
            assert measurement.ts_utc == run.run_start_ts_utc + timedelta(
                hours=measurement.time_hours
            )
            assert measurement.time_source == "projected"

        assays = db.query(AssayResult).filter(AssayResult.run_id == run.id).all()
        assert assays
        for assay in assays:
            assert assay.unit_id is not None
            assert assay.measurement_type_version is not None
            evidence = assay.result_metadata["scientific_unit_evidence"]
            assert evidence["source_unit_id"] == str(assay.unit_id)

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

        row_counts = {
            "measurements_raw": db.query(MeasurementRaw).count(),
            "measurements_normalized": db.query(MeasurementNormalized).count(),
            "measurements": len(measurements),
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


def _generated_entry(tmp_path):
    manifest_path = _one_entry_manifest(tmp_path / "corpus")
    entry = json.loads(manifest_path.read_text())
    return manifest_path.parent, entry


def _retained_copy(base_dir, entry, storage_root, workspace_id, *, with_truth=True):
    source_id = uuid4()
    directory = storage_root / str(source_id)
    directory.mkdir(parents=True)
    shutil.copy2(base_dir / entry["csv_path"], directory / entry["csv_path"])
    if with_truth:
        shutil.copy2(base_dir / entry["truth_path"], directory / entry["truth_path"])
    (directory / SOURCE_IDENTITY_MARKER).write_bytes(_source_identity(source_id, workspace_id))
    return source_id, directory


def test_reconcile_plans_only_artifacts_whose_retained_bytes_differ(tmp_path):
    base_dir, entry = _generated_entry(tmp_path)
    storage_root = tmp_path / "retained"
    workspace_id = uuid4()
    source_id, directory = _retained_copy(
        base_dir, entry, storage_root, workspace_id, with_truth=False
    )
    csv_path, truth_path = base_dir / entry["csv_path"], base_dir / entry["truth_path"]

    missing_truth = _changed_artifacts(
        source_id,
        workspace_id,
        csv_path,
        truth_path,
        entry,
        assay_csv=None,
        storage_root=storage_root,
    )
    assert missing_truth.paths == (directory / truth_path.name,)
    assert missing_truth.max_bytes == truth_path.stat().st_size

    shutil.copy2(truth_path, directory / truth_path.name)
    assert (
        _changed_artifacts(
            source_id,
            workspace_id,
            csv_path,
            truth_path,
            entry,
            assay_csv=None,
            storage_root=storage_root,
        )
        is None
    )

    assay_csv = b"sample_code,analyte,value,unit,sample_time_hours\nS1,titer,1,g/L,0\n"
    missing_assays = _changed_artifacts(
        source_id,
        workspace_id,
        csv_path,
        truth_path,
        entry,
        assay_csv=assay_csv,
        storage_root=storage_root,
    )
    assert len(missing_assays.paths) == 1
    assert missing_assays.max_bytes == len(assay_csv)
    missing_assays.paths[0].write_bytes(assay_csv)

    (directory / csv_path.name).write_bytes(csv_path.read_bytes() + b"\n")
    changed_csv = _changed_artifacts(
        source_id,
        workspace_id,
        csv_path,
        truth_path,
        entry,
        assay_csv=assay_csv,
        storage_root=storage_root,
    )
    assert changed_csv.paths == (directory / csv_path.name,)


def test_orphan_sweep_deletes_only_unheld_unpinned_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(retained_storage, "LOCK_WAIT_SECONDS", 0.015)
    base_dir, entry = _generated_entry(tmp_path)
    storage_root = tmp_path / "retained"
    workspace_id = uuid4()
    _, held = _retained_copy(base_dir, entry, storage_root, workspace_id)
    _, pinned = _retained_copy(base_dir, entry, storage_root, workspace_id)
    _, orphan = _retained_copy(base_dir, entry, storage_root, workspace_id)
    db = MagicMock()
    db.get.return_value = None

    def refuse_pinned(db, *, storage_root, paths):
        with pytest.raises(RetainedStorageError, match="busy"):
            with retained_file_exclusion(storage_root, paths):
                pytest.fail("pin check must run under the sweep's own exclusion")
        if paths == (pinned,):
            raise RetainedStorageError("retained_evidence_pinned")

    monkeypatch.setattr("app.db.corpus.loader.assert_retained_paths_unpinned", refuse_pinned)
    with retained_file_exclusion(storage_root, (held,)):
        _remove_orphaned_retained_sources(db, workspace_id, storage_root=storage_root, warnings=[])

    assert held.exists()
    assert pinned.exists()
    assert not orphan.exists()


def _configure_capacity(db, storage_root, *, minimum_free_bytes):
    storage_root.mkdir(parents=True, exist_ok=True)
    capacity = RetainedStorageCapacity(
        id=1,
        volume_device=storage_root.stat().st_dev,
        minimum_free_bytes=minimum_free_bytes,
        reserved_bytes=0,
        measurement_digest=hashlib.sha256(
            b"synthetic unit-test capacity, not deployment approval"
        ).hexdigest(),
    )
    db.add(capacity)
    db.commit()
    return capacity


def _pin_original_source(db, *, workspace, source, uploaded, storage_root):
    """Publish a minimal complete retained graph that pins this source's original upload."""
    capacity = db.get(RetainedStorageCapacity, 1)
    reservation = ScientificStorageReservation(
        id=uuid4(),
        workspace_id=workspace.id,
        request_id=uuid4(),
        attempt_id=uuid4(),
        purpose="scalar",
        byte_ceiling=1024,
        remaining_bytes=1024,
        state="active",
    )
    budget = ScientificStorageBudget(
        workspace_id=workspace.id,
        retained_limit_bytes=1024,
        accounted_bytes=0,
        reserved_bytes=1024,
        measurement_digest=capacity.measurement_digest,
    )
    capacity.reserved_bytes += 1024
    db.add_all([reservation, budget])
    db.commit()
    with retained_file_exclusion(storage_root, (storage_root / ".scientific-inputs",)):
        chunk = install_retained_chunk(storage_root, workspace.id, b"{}\n", checkpoint=lambda: None)
    blob = ScientificBlob(
        id=uuid4(),
        workspace_id=workspace.id,
        sha256=chunk.sha256,
        byte_length=chunk.byte_length,
        storage_key=chunk.storage_key,
        format_version=1,
        creating_reservation_id=reservation.id,
    )
    db.add(blob)
    reservation.remaining_bytes -= chunk.byte_length
    capacity.reserved_bytes -= chunk.byte_length
    budget.reserved_bytes -= chunk.byte_length
    budget.accounted_bytes += chunk.byte_length
    db.commit()
    manifest = ScientificInputManifest(
        id=uuid4(),
        workspace_id=workspace.id,
        run_id=source.run_id,
        schema_version=1,
        root_sha256="b" * 64,
        context={},
        observed_count=0,
        chunk_count=1,
        chunk_bytes=chunk.byte_length,
        source_count=1,
    )
    db.add(manifest)
    db.flush()
    db.add(
        ScientificManifestChunk(
            manifest_id=manifest.id,
            workspace_id=workspace.id,
            ordinal=0,
            blob_id=blob.id,
            kind="provenance",
            record_count=1,
            byte_length=chunk.byte_length,
        )
    )
    db.flush()
    db.add(
        ScientificManifestSource(
            manifest_id=manifest.id,
            workspace_id=workspace.id,
            data_source_id=source.id,
            uploaded_file_id=uploaded.id,
            original_storage_key=uploaded.file_path,
            storage_key=uploaded.file_path,
            role="original_upload",
            sha256=source.checksum,
            byte_length=resolve_upload_path(uploaded.file_path, storage_root=storage_root)
            .stat()
            .st_size,
            provenance_chunk_ordinal=0,
        )
    )
    db.flush()
    execution = AnalysisRun(
        id=uuid4(),
        workspace_id=workspace.id,
        run_id=source.run_id,
        input_manifest_id=manifest.id,
        analysis_type="scientific_scalar",
        method_version="min:v1",
        status="completed",
    )
    db.add(execution)
    db.flush()
    db.add(
        AnalysisResult(
            id=uuid4(),
            analysis_run_id=execution.id,
            result_type="scientific_scalar",
            scalar_outputs={"outcome": "missing"},
        )
    )
    db.commit()


@pytest.mark.integration
def test_exhausted_volume_capacity_refuses_the_entry_before_any_byte(requires_postgres, tmp_path):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "capacity-exhausted")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        _configure_capacity(db, storage_root, minimum_free_bytes=2**62)

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=storage_root,
        )

        assert (result.created, result.failed) == (0, 1)
        assert "retained_capacity_exhausted" in result.errors[0]
        assert db.query(Run).count() == 0
        assert db.query(ScientificStorageReservation).count() == 0
        assert [entry.name for entry in storage_root.iterdir()] == []
        assert db.query(CorpusLoadItem).one().status == "failed"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_committed_source_releases_exactly_its_admission(requires_postgres, tmp_path):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "capacity-published")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        capacity = _configure_capacity(db, storage_root, minimum_free_bytes=0)

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=storage_root,
        )

        assert (result.created, result.failed, result.warnings) == (1, 0, [])
        reservation = db.query(ScientificStorageReservation).one()
        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
        assay_source = db.query(DataSource).filter_by(source_kind="assay").one()
        assay_upload = db.get(UploadedFile, assay_source.uploaded_file_id)
        retained = sorted((storage_root / str(source.id)).iterdir())
        assert [path.name for path in retained] == sorted(
            [SOURCE_IDENTITY_MARKER, Path(assay_upload.file_path).name, *(Path(p).name for p in (
                json.loads(manifest_path.read_text())[key] for key in ("csv_path", "truth_path")
            ))]
        )
        assert reservation.byte_ceiling == sum(path.stat().st_size for path in retained)
        assert (reservation.state, reservation.remaining_bytes) == ("published", 0)
        db.refresh(capacity)
        assert capacity.reserved_bytes == 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_reconciler_lists_a_committed_source_whose_admission_was_never_released(
    requires_postgres, tmp_path, monkeypatch
):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "capacity-unsettled")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        capacity = _configure_capacity(db, storage_root, minimum_free_bytes=0)

        def fail_accounting(*args, **kwargs):
            raise RuntimeError("accounting unavailable")

        with monkeypatch.context() as patch:
            patch.setattr("app.db.corpus.loader.finish_retained_upload", fail_accounting)
            result = load_corpus(
                db,
                manifest_path,
                workspace=workspace,
                actor="acceptance-test",
                storage_root=storage_root,
            )
        assert result.created == 1
        reservation = db.query(ScientificStorageReservation).one()

        results = retained_storage.reconcile_upload_reservations(
            engine, storage_root=storage_root, older_than=timedelta(0), apply=True
        )

        assert [(item.reservation_id, item.outcome, item.reason) for item in results] == [
            (reservation.id, "needs_operator", "writer_files_present")
        ]
        db.refresh(reservation)
        db.refresh(capacity)
        assert (reservation.state, reservation.remaining_bytes) == (
            "active",
            reservation.byte_ceiling,
        )
        assert capacity.reserved_bytes == reservation.byte_ceiling
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_failed_entry_abandons_its_admission_after_removing_its_files(
    requires_postgres, tmp_path
):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "capacity-abandoned")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        capacity = _configure_capacity(db, storage_root, minimum_free_bytes=0)

        def fail_before_commit(stage, key):
            if stage == "before_entry_commit":
                raise RuntimeError(f"simulated failure for {key}")

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            fault_hook=fail_before_commit,
            storage_root=storage_root,
        )

        assert (result.failed, result.warnings) == (1, [])
        reservation = db.query(ScientificStorageReservation).one()
        assert (reservation.state, reservation.remaining_bytes) == ("abandoned", 0)
        db.refresh(capacity)
        assert capacity.reserved_bytes == 0
        assert [entry.name for entry in storage_root.iterdir()] == []
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_pinned_source_is_reused_on_its_inode_and_never_replaced(requires_postgres, tmp_path):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "pinned-reconcile")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        _configure_capacity(db, storage_root, minimum_free_bytes=0)
        load = lambda: load_corpus(  # noqa: E731
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=storage_root,
        )
        assert load().created == 1
        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        _pin_original_source(
            db, workspace=workspace, source=source, uploaded=uploaded, storage_root=storage_root
        )
        retained_csv = resolve_upload_path(uploaded.file_path, storage_root=storage_root)
        retained_truth = resolve_upload_path(
            uploaded.upload_metadata["synthetic_truth_path"], storage_root=storage_root
        )
        csv_identity = (retained_csv.stat().st_ino, retained_csv.stat().st_mtime_ns)
        retained_truth.unlink()

        restored = load()

        assert (restored.skipped, restored.failed) == (1, 0)
        assert retained_truth.is_file()
        assert (retained_csv.stat().st_ino, retained_csv.stat().st_mtime_ns) == csv_identity
        truth_reservation = (
            db.query(ScientificStorageReservation)
            .filter(ScientificStorageReservation.purpose == "upload")
            .order_by(ScientificStorageReservation.created_at.desc())
            .first()
        )
        assert truth_reservation.byte_ceiling == retained_truth.stat().st_size
        assert truth_reservation.state == "published"

        corrupted = retained_csv.read_bytes() + b"\n"
        retained_csv.write_bytes(corrupted)

        refused = load()

        assert (refused.skipped, refused.failed) == (0, 1)
        assert "retained_evidence_pinned" in refused.errors[0]
        assert retained_csv.read_bytes() == corrupted
        assert db.query(CorpusLoadItem).one().status == "failed"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_lost_commit_acknowledgement_keeps_the_published_entry_and_its_bytes(
    requires_postgres, tmp_path
):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "commit-ack-lost")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        _configure_capacity(db, storage_root, minimum_free_bytes=0)
        real_commit = db.commit

        def commit_then_lose_the_acknowledgement():
            db.commit = real_commit
            real_commit()
            raise RuntimeError("connection dropped after commit")

        def swap_commit(stage, key):
            if stage == "before_entry_commit":
                db.commit = commit_then_lose_the_acknowledgement

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            fault_hook=swap_commit,
            storage_root=storage_root,
        )

        assert (result.created, result.failed, result.errors) == (1, 0, [])
        assert len(result.warnings) == 1 and "acknowledgement lost" in result.warnings[0]
        item = db.query(CorpusLoadItem).one()
        run = db.query(Run).one()
        assert (item.status, item.run_id) == ("completed", run.id)
        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
        assert (storage_root / str(source.id) / SOURCE_IDENTITY_MARKER).is_file()
        assert db.query(ScientificStorageReservation).one().state == "published"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_a_directory_already_at_the_new_source_path_is_left_untouched(
    requires_postgres, tmp_path, monkeypatch
):
    session_factory, engine = _session_factory()
    db = session_factory()
    try:
        workspace = _seed_workspace(db, "preexisting-directory")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        storage_root = tmp_path / "retained"
        _configure_capacity(db, storage_root, minimum_free_bytes=0)
        taken = uuid4()
        stranger = storage_root / str(taken) / "not-ours.bin"
        stranger.parent.mkdir(parents=True)
        stranger.write_bytes(b"someone else's bytes")
        ids = iter([taken])
        monkeypatch.setattr("app.db.corpus.loader.uuid4", lambda: next(ids, None) or uuid4())

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="acceptance-test",
            storage_root=storage_root,
        )

        assert (result.created, result.failed) == (0, 1)
        assert "already exists" in result.errors[0]
        assert stranger.read_bytes() == b"someone else's bytes"
        assert sorted(path.name for path in stranger.parent.iterdir()) == ["not-ours.bin"]
        assert db.query(Run).count() == 0
        assert db.query(ScientificStorageReservation).count() == 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_orphan_sweep_propagates_unexpected_storage_refusal(
    requires_postgres, tmp_path, monkeypatch
):
    session_factory, engine = _session_factory()
    try:
        with session_factory() as db:
            workspace = _seed_workspace(db, "unexpected-refusal")
            manifest_path = _one_entry_manifest(tmp_path / "load")
            base_dir, entry = _generated_entry(tmp_path)
            storage_root = tmp_path / "retained"
            _, directory = _retained_copy(base_dir, entry, storage_root, workspace.id)
            monkeypatch.setattr(
                "app.db.corpus.loader.assert_retained_paths_unpinned",
                MagicMock(side_effect=RetainedStorageError("retained_path_invalid")),
            )
            with pytest.raises(RetainedStorageError, match="retained_path_invalid"):
                load_corpus(
                    db,
                    manifest_path,
                    workspace=workspace,
                    actor="acceptance-test",
                    storage_root=storage_root,
                )
            assert directory.exists()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_failed_item_is_recorded_before_orphan_sweep_refusal(
    requires_postgres, tmp_path, monkeypatch
):
    session_factory, engine = _session_factory()
    try:
        with session_factory() as db:
            workspace = _seed_workspace(db, "failure-before-sweep")
            manifest_path = _one_entry_manifest(tmp_path / "corpus")

            def fail_before_commit(stage, key):
                if stage == "before_entry_commit":
                    monkeypatch.setattr(
                        "app.db.corpus.loader._remove_orphaned_retained_sources",
                        MagicMock(side_effect=RetainedStorageError("retained_path_invalid")),
                    )
                    raise RuntimeError("original entry failure")

            with pytest.raises(RetainedStorageError, match="retained_path_invalid"):
                load_corpus(
                    db, manifest_path, workspace=workspace, actor="acceptance-test",
                    storage_root=tmp_path / "retained", fault_hook=fail_before_commit,
                )
        with session_factory() as db:
            item = db.query(CorpusLoadItem).one()
            assert item.status == "failed"
            assert item.error_message == "original entry failure"
    finally:
        engine.dispose()
