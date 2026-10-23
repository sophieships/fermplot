"""Acceptance tests for the corpus absolute-timestamp backfill."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.backfill_corpus_timestamps import (
    BackfillCorpusTimestampsError,
    backfill_workspace_corpus_timestamps,
)
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.loader import corpus_timeline, read_manifest
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CorpusLoad,
    DataSource,
    DataSourceOriginProvenance,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Workspace,
)

STALE_EPOCH = datetime(2025, 1, 1, tzinfo=timezone.utc)
RUN_START = datetime(2026, 8, 24, 9, 0, tzinfo=timezone.utc)
DURATION_H = 336.0
FEED_START_H = 72.0
INDUCTION_H = 74.16
CORPUS_RUN_KEY = "company_history:0015"

LOAD_ANCHOR = RUN_START
CORPUS_NAME = "backfill-rebase-corpus"
PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
REBASE_SPECS = (
    ("company_history:0001", 0, DURATION_H),
    ("company_history:0002", 400, 72.0),
)


def _session() -> Session:
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine)()


def _workspace(db: Session, slug: str = "backfill-corpus") -> Workspace:
    seed_metrics(db)
    workspace = Workspace(slug=slug, name="Backfill Corpus", status="active")
    db.add(workspace)
    db.commit()
    return workspace


def _stale_corpus_run(
    db: Session,
    workspace: Workspace,
    *,
    corpus: bool = True,
    corpus_run_key: str = CORPUS_RUN_KEY,
    name: str = "fp_mab_310_redwood_0015",
    duration_h: float = DURATION_H,
    feed_start_h: float = FEED_START_H,
    induction_h: float = INDUCTION_H,
) -> Run:
    """Create one run in the shape the corpus loader used to leave behind."""
    run = Run(
        workspace_id=workspace.id,
        name=name,
        status="completed",
        timezone="America/Los_Angeles",
        origin_ts_utc=RUN_START,
        origin_kind="declared",
        run_start_ts_utc=RUN_START,
        run_end_ts_utc=RUN_START + timedelta(hours=duration_h),
        run_metadata={"corpus_run_key": corpus_run_key} if corpus else {"synthetic": True},
    )
    db.add(run)
    db.flush()

    metric = db.query(MeasurementType).filter(MeasurementType.code == "ph").one()
    _relative_frame_measurements(db, workspace, run, metric, duration_h)
    for event_type, time_hours in (
        ("inoculation", 0.0),
        ("feed_start", feed_start_h),
        ("induction", induction_h),
        ("harvest", duration_h),
    ):
        db.add(
            RunEvent(
                run_id=run.id,
                event_type=event_type,
                event_ts_utc=STALE_EPOCH + timedelta(hours=time_hours),
                time_source="synthetic",
                description=f"Synthetic {event_type}",
            )
        )
    db.add(
        Sample(
            run_id=run.id,
            sample_code="S1",
            sample_time_hours=feed_start_h,
            sample_ts_utc=STALE_EPOCH + timedelta(hours=feed_start_h),
        )
    )
    for phase_type, start_h, end_h in (
        ("batch", 0.0, feed_start_h),
        ("feed", feed_start_h, feed_start_h),
        ("production", feed_start_h, duration_h),
    ):
        db.add(
            ProcessPhase(
                run_id=run.id,
                phase_type=phase_type,
                start_time_hours=start_h,
                end_time_hours=end_h,
                description=f"Synthetic {phase_type} phase",
            )
        )
    db.commit()
    return run


def _relative_frame_measurements(
    db: Session,
    workspace: Workspace,
    run: Run,
    metric: MeasurementType,
    duration_h: float,
) -> None:
    """Give the run the lineage a corpus load leaves: a relative-frame source in three layers."""
    source = DataSource(
        workspace_id=workspace.id,
        run_id=run.id,
        source_type="csv_upload",
        source_name=run.name,
        origin_provenance=DataSourceOriginProvenance.RELATIVE_FRAME,
    )
    db.add(source)
    db.flush()
    job = IngestionJob(
        data_source_id=source.id,
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.flush()
    for index in range(4):
        time_hours = index * duration_h / 3
        raw = MeasurementRaw(
            job_id=job.id,
            data_source_id=source.id,
            row_index=index,
            column_name="pH",
            time_hours=time_hours,
            value_raw="7.0",
            value_numeric=7.0,
        )
        db.add(raw)
        db.flush()
        normalized = MeasurementNormalized(
            raw_measurement_id=raw.id,
            job_id=job.id,
            data_source_id=source.id,
            measurement_type_id=metric.id,
            time_hours=time_hours,
            value_numeric=7.0,
        )
        db.add(normalized)
        db.flush()
        db.add(
            Measurement(
                workspace_id=workspace.id,
                run_id=run.id,
                measurement_type_id=metric.id,
                time_hours=time_hours,
                ts_utc=None,
                value_numeric=7.0,
                quality="good",
                normalized_measurement_id=normalized.id,
                ingestion_job_id=job.id,
            )
        )


def _corpus_manifest(tmp_path: Path, specs=REBASE_SPECS, *, corpus_name: str = CORPUS_NAME) -> Path:
    """Write a manifest placing each run key at its own day offset."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = json.loads((PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()[0])
    entries = []
    for corpus_run_key, run_start_day, duration_h in specs:
        feed_start_h = round(duration_h / 4, 2)
        induction_h = feed_start_h + 2.0
        entry = dict(source)
        entry.update(
            corpus_name=corpus_name,
            campaign=corpus_name,
            corpus_run_key=corpus_run_key,
            run_name=corpus_run_key.replace(":", "_"),
            run_start_day=run_start_day,
            expected_run_count=len(specs),
            expected_measurement_count=None,
            phases=[
                {"phase_type": "batch", "start_time_hours": 0.0, "end_time_hours": feed_start_h},
                {
                    "phase_type": "feed",
                    "start_time_hours": feed_start_h,
                    "end_time_hours": induction_h,
                },
                {
                    "phase_type": "production",
                    "start_time_hours": induction_h,
                    "end_time_hours": duration_h,
                },
            ],
            events=[
                {"event_type": "inoculation", "description": "Inoculation", "time_hours": 0.0},
                {
                    "event_type": "harvest",
                    "description": "Harvest",
                    "time_hours": duration_h,
                },
            ],
            corpus_fingerprint="0" * 64,
            entry_fingerprint="0" * 64,
        )
        manifest = SyntheticRunManifest.model_validate(entry)
        entries.append(
            manifest.model_copy(update={"entry_fingerprint": entry_fingerprint(manifest)})
        )
    fingerprint = canonical_digest(
        [
            manifest_fingerprint_payload(manifest)
            for manifest in sorted(entries, key=lambda item: item.corpus_run_key)
        ],
        ASCII_COMPACT,
    )
    path = tmp_path / "manifest.jsonl"
    path.write_text(
        "".join(
            manifest.model_copy(update={"corpus_fingerprint": fingerprint}).model_dump_json() + "\n"
            for manifest in entries
        )
    )
    return path


def _ledger(
    db: Session,
    workspace: Workspace,
    manifest_path: Path,
    *,
    corpus_fingerprint: str | None = None,
) -> CorpusLoad:
    """Record the load the corpus runs came from, anchored at LOAD_ANCHOR."""
    entries = read_manifest(manifest_path)
    first = entries[0]
    ledger = CorpusLoad(
        workspace_id=workspace.id,
        corpus_name=first["corpus_name"],
        corpus_fingerprint=corpus_fingerprint or first["corpus_fingerprint"],
        manifest_schema_version=first["manifest_schema_version"],
        generator_revision=first["generator_revision"],
        expected_run_count=len(entries),
        actor_label="tests",
        status="completed",
        created_at=LOAD_ANCHOR,
    )
    db.add(ledger)
    db.commit()
    return ledger


def _corpus_runs_at_load_time(db: Session, workspace: Workspace) -> list[Run]:
    """Create one stale run per REBASE_SPECS entry, all starting at load time."""
    return [
        _stale_corpus_run(
            db,
            workspace,
            corpus_run_key=corpus_run_key,
            name=corpus_run_key.replace(":", "_"),
            duration_h=duration_h,
        )
        for corpus_run_key, _run_start_day, duration_h in REBASE_SPECS
    ]


def _by_key(db: Session, workspace: Workspace) -> dict[str, Run]:
    db.expire_all()
    return {
        run.run_metadata["corpus_run_key"]: run
        for run in db.query(Run).filter(Run.workspace_id == workspace.id).all()
    }


def _phases(db: Session, run: Run) -> dict[str, ProcessPhase]:
    return {
        phase.phase_type: phase
        for phase in db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
    }


@pytest.mark.integration
def test_dry_run_reports_the_repair_without_writing(requires_postgres):
    db = _session()
    try:
        workspace = _workspace(db)
        run = _stale_corpus_run(db, workspace)

        result = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            dry_run=True,
        )

        assert result.corpus_runs == 1
        assert result.measurements == 4
        assert result.events == 4
        assert result.phases == 3
        assert result.feed_phases_repaired == 1
        db.expire_all()
        assert db.query(Measurement).filter(Measurement.ts_utc.isnot(None)).count() == 0
        assert _phases(db, run)["feed"].end_time_hours == FEED_START_H
        assert db.get(Run, run.id).data_revision == 0
    finally:
        db.close()


@pytest.mark.integration
def test_backfill_anchors_every_timestamp_to_the_run_start(requires_postgres):
    db = _session()
    try:
        workspace = _workspace(db)
        run = _stale_corpus_run(db, workspace)

        result = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert result.measurements == 4
        db.expire_all()
        assert db.get(Run, run.id).data_revision == 1
        measurements = db.query(Measurement).filter(Measurement.run_id == run.id).all()
        assert db.get(Run, run.id).origin_ts_utc == RUN_START
        for measurement in measurements:
            assert measurement.ts_utc == RUN_START + timedelta(hours=measurement.time_hours)
            assert measurement.time_source == "projected"

        events = db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        by_type = {event.event_type: event.event_ts_utc for event in events}
        assert by_type["inoculation"] == RUN_START
        assert by_type["induction"] == RUN_START + timedelta(hours=INDUCTION_H)
        assert by_type["harvest"] == RUN_START + timedelta(hours=DURATION_H)
        for event_ts in by_type.values():
            assert RUN_START <= event_ts <= RUN_START + timedelta(hours=DURATION_H)

        phases = _phases(db, run)
        assert phases["batch"].start_ts_utc == RUN_START
        assert phases["production"].end_ts_utc == RUN_START + timedelta(hours=DURATION_H)
        feed = phases["feed"]
        assert feed.end_time_hours == pytest.approx(INDUCTION_H)
        assert phases["production"].start_time_hours == pytest.approx(INDUCTION_H)
        assert feed.end_ts_utc > feed.start_ts_utc
    finally:
        db.close()


@pytest.mark.integration
def test_second_sweep_writes_nothing(requires_postgres):
    db = _session()
    try:
        workspace = _workspace(db)
        run = _stale_corpus_run(db, workspace)
        backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        repeat = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert repeat.corpus_runs == 1
        assert repeat.outcomes == ()
        assert repeat.measurements == 0
        assert repeat.events == 0
        assert repeat.phases == 0
        db.expire_all()
        assert db.get(Run, run.id).data_revision == 1
    finally:
        db.close()


@pytest.mark.integration
def test_runs_outside_the_corpus_are_left_alone(requires_postgres):
    db = _session()
    try:
        workspace = _workspace(db)
        run = _stale_corpus_run(db, workspace, corpus=False)

        result = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert result.corpus_runs == 0
        assert result.outcomes == ()
        db.expire_all()
        assert db.query(Measurement).filter(Measurement.run_id == run.id).count() == 4
        assert db.query(Measurement).filter(Measurement.ts_utc.isnot(None)).count() == 0
    finally:
        db.close()


@pytest.mark.integration
def test_unknown_workspace_is_refused(requires_postgres):
    db = _session()
    try:
        _workspace(db)
        with pytest.raises(BackfillCorpusTimestampsError, match="No workspace with slug"):
            backfill_workspace_corpus_timestamps(db, workspace_slug="not-a-workspace")
    finally:
        db.close()


@pytest.mark.integration
def test_rebased_starts_match_the_loader_timeline(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        result = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        entries = read_manifest(manifest_path)
        timeline = corpus_timeline(entries, LOAD_ANCHOR)
        assert result.timeline_epoch == timeline.epoch
        assert result.origins_declared == len(REBASE_SPECS)
        runs = _by_key(db, workspace)
        for entry in entries:
            run = runs[entry["corpus_run_key"]]
            assert run.run_start_ts_utc == timeline.run_start(entry)
    finally:
        db.close()


@pytest.mark.integration
def test_rebase_restates_the_whole_run_from_its_new_start(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        run = _by_key(db, workspace)["company_history:0001"]
        start = run.run_start_ts_utc
        assert start < RUN_START
        for measurement in db.query(Measurement).filter(Measurement.run_id == run.id).all():
            assert measurement.ts_utc == start + timedelta(hours=measurement.time_hours)
        events = db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        by_type = {event.event_type: event.event_ts_utc for event in events}
        assert by_type["inoculation"] == start
        assert by_type["harvest"] == start + timedelta(hours=DURATION_H)
        assert _phases(db, run)["batch"].start_ts_utc == start
        assert run.run_end_ts_utc == start + timedelta(hours=DURATION_H)
    finally:
        db.close()


@pytest.mark.integration
def test_rebase_leaves_every_row_in_the_declared_origin_frame(requires_postgres, tmp_path):
    """The documented repair moves the origin, not just the boundary (#633 rework 3)."""
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        for run in _by_key(db, workspace).values():
            assert run.origin_kind == "declared"
            assert run.origin_ts_utc == run.run_start_ts_utc
            rows = db.query(Measurement).filter(Measurement.run_id == run.id).all()
            assert rows
            for measurement in rows:
                elapsed = (measurement.ts_utc - run.origin_ts_utc).total_seconds() / 3600
                assert elapsed == pytest.approx(measurement.time_hours)
            for phase in _phases(db, run).values():
                start = (phase.start_ts_utc - run.origin_ts_utc).total_seconds() / 3600
                end = (phase.end_ts_utc - run.origin_ts_utc).total_seconds() / 3600
                assert start == pytest.approx(phase.start_time_hours)
                assert end == pytest.approx(phase.end_time_hours)
            samples = db.query(Sample).filter(Sample.run_id == run.id).all()
            assert samples
            for sample in samples:
                elapsed = (sample.sample_ts_utc - run.origin_ts_utc).total_seconds() / 3600
                assert elapsed == pytest.approx(sample.sample_time_hours)
            events = {
                event.event_type: event.event_ts_utc
                for event in db.query(RunEvent).filter(RunEvent.run_id == run.id)
            }
            assert events["inoculation"] == run.origin_ts_utc
    finally:
        db.close()


@pytest.mark.integration
def test_rebase_spreads_the_corpus_over_distinct_days_inside_the_load(
    requires_postgres,
    tmp_path,
):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        runs = list(_by_key(db, workspace).values())
        start_days = {run.run_start_ts_utc.date() for run in runs}
        assert len(start_days) == len(REBASE_SPECS)
        assert max(run.run_end_ts_utc for run in runs) <= LOAD_ANCHOR
        assert min(run.run_start_ts_utc for run in runs) < LOAD_ANCHOR - timedelta(days=400)
    finally:
        db.close()


@pytest.mark.integration
def test_rebase_dry_run_previews_the_real_run_without_writing(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        preview = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
            dry_run=True,
        )

        assert preview.dry_run is True
        for run in _by_key(db, workspace).values():
            assert run.run_start_ts_utc == RUN_START
        assert db.query(Measurement).filter(Measurement.ts_utc.isnot(None)).count() == 0

        written = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        assert preview.timeline_epoch == written.timeline_epoch
        assert preview.origins_declared == written.origins_declared
        assert preview.measurements == written.measurements
        assert preview.events == written.events
        assert preview.phases == written.phases
        assert preview.feed_phases_repaired == written.feed_phases_repaired
    finally:
        db.close()


@pytest.mark.integration
def test_second_rebase_writes_nothing(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)
        first = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )
        starts = {key: run.run_start_ts_utc for key, run in _by_key(db, workspace).items()}

        repeat = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=workspace.slug,
            manifest_path=manifest_path,
        )

        assert first.outcomes != ()
        assert repeat.corpus_runs == len(REBASE_SPECS)
        assert repeat.outcomes == ()
        assert repeat.origins_declared == 0
        assert {key: run.run_start_ts_utc for key, run in _by_key(db, workspace).items()} == starts
    finally:
        db.close()


@pytest.mark.integration
def test_a_manifest_from_another_generation_is_refused(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path, corpus_fingerprint="a" * 64)
        _corpus_runs_at_load_time(db, workspace)

        with pytest.raises(BackfillCorpusTimestampsError, match="not the corpus loaded into"):
            backfill_workspace_corpus_timestamps(
                db,
                workspace_slug=workspace.slug,
                manifest_path=manifest_path,
            )

        for run in _by_key(db, workspace).values():
            assert run.run_start_ts_utc == RUN_START
    finally:
        db.close()


@pytest.mark.integration
def test_a_corpus_run_the_manifest_omits_is_refused(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus", specs=REBASE_SPECS[:1])
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        with pytest.raises(BackfillCorpusTimestampsError, match="company_history:0002"):
            backfill_workspace_corpus_timestamps(
                db,
                workspace_slug=workspace.slug,
                manifest_path=manifest_path,
            )

        for run in _by_key(db, workspace).values():
            assert run.run_start_ts_utc == RUN_START
    finally:
        db.close()


@pytest.mark.integration
def test_a_corpus_the_workspace_never_loaded_is_refused(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _corpus_runs_at_load_time(db, workspace)

        with pytest.raises(BackfillCorpusTimestampsError, match="no load ledger for corpus"):
            backfill_workspace_corpus_timestamps(
                db,
                workspace_slug=workspace.slug,
                manifest_path=manifest_path,
            )
    finally:
        db.close()


@pytest.mark.integration
def test_without_the_manifest_the_sweep_leaves_starts_alone(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _workspace(db)
        manifest_path = _corpus_manifest(tmp_path / "corpus")
        _ledger(db, workspace, manifest_path)
        _corpus_runs_at_load_time(db, workspace)

        result = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert result.timeline_epoch is None
        assert result.origins_declared == 0
        for run in _by_key(db, workspace).values():
            assert run.run_start_ts_utc == RUN_START
    finally:
        db.close()
