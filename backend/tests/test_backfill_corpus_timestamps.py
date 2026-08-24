"""Acceptance tests for the corpus absolute-timestamp backfill."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.backfill_corpus_timestamps import (
    BackfillCorpusTimestampsError,
    backfill_workspace_corpus_timestamps,
)
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    Measurement,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Workspace,
)

# What a corpus loaded before #533 looks like: the run sits on the calendar, its
# events sit at the loader's old fixed epoch, and nothing else is absolute.
STALE_EPOCH = datetime(2025, 1, 1, tzinfo=timezone.utc)
RUN_START = datetime(2026, 8, 24, 9, 0, tzinfo=timezone.utc)
DURATION_H = 336.0
FEED_START_H = 72.0
INDUCTION_H = 74.16


def _session() -> Session:
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine)()


def _workspace(db: Session, slug: str = "backfill-corpus") -> Workspace:
    seed_metrics(db)
    workspace = Workspace(slug=slug, name="Backfill Corpus", status="active")
    db.add(workspace)
    db.commit()
    return workspace


def _stale_corpus_run(db: Session, workspace: Workspace, *, corpus: bool = True) -> Run:
    """Create one run in the shape the corpus loader used to leave behind."""
    run = Run(
        workspace_id=workspace.id,
        name="fp_mab_310_redwood_0015",
        status="completed",
        timezone="America/Los_Angeles",
        run_start_ts_utc=RUN_START,
        run_end_ts_utc=RUN_START + timedelta(hours=DURATION_H),
        run_metadata={"corpus_run_key": "company_history:0015"} if corpus else {"synthetic": True},
    )
    db.add(run)
    db.flush()

    metric = db.query(MeasurementType).filter(MeasurementType.code == "ph").one()
    for index in range(4):
        db.add(
            Measurement(
                workspace_id=workspace.id,
                run_id=run.id,
                measurement_type_id=metric.id,
                time_hours=index * 24.0,
                ts_utc=None,
                value_numeric=7.0,
                quality="good",
            )
        )
    for event_type, time_hours in (
        ("inoculation", 0.0),
        ("feed_start", FEED_START_H),
        ("induction", INDUCTION_H),
        ("harvest", DURATION_H),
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
    for phase_type, start_h, end_h in (
        ("batch", 0.0, FEED_START_H),
        ("feed", FEED_START_H, FEED_START_H),
        ("production", FEED_START_H, DURATION_H),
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


def _phases(db: Session, run: Run) -> dict[str, ProcessPhase]:
    return {
        phase.phase_type: phase
        for phase in db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
    }


@pytest.mark.integration
def test_dry_run_reports_the_repair_without_writing(requires_postgres):
    """A preview counts every stale row and leaves the database untouched."""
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
    finally:
        db.close()


@pytest.mark.integration
def test_backfill_anchors_every_timestamp_to_the_run_start(requires_postgres):
    """Measurements, events and phases all land inside the run's own window."""
    db = _session()
    try:
        workspace = _workspace(db)
        run = _stale_corpus_run(db, workspace)

        result = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert result.measurements == 4
        db.expire_all()
        measurements = db.query(Measurement).filter(Measurement.run_id == run.id).all()
        for measurement in measurements:
            assert measurement.ts_utc == RUN_START + timedelta(hours=measurement.time_hours)
            assert measurement.time_source == "synthetic"
            assert measurement.timezone == run.timezone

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
        # The zero-length feed phase takes the run's own induction as its end.
        assert feed.end_time_hours == pytest.approx(INDUCTION_H)
        assert phases["production"].start_time_hours == pytest.approx(INDUCTION_H)
        assert feed.end_ts_utc > feed.start_ts_utc
    finally:
        db.close()


@pytest.mark.integration
def test_second_sweep_writes_nothing(requires_postgres):
    """The command is safe to re-run: a repaired corpus reports no work."""
    db = _session()
    try:
        workspace = _workspace(db)
        _stale_corpus_run(db, workspace)
        backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        repeat = backfill_workspace_corpus_timestamps(db, workspace_slug=workspace.slug)

        assert repeat.corpus_runs == 1
        assert repeat.outcomes == ()
        assert repeat.measurements == 0
        assert repeat.events == 0
        assert repeat.phases == 0
    finally:
        db.close()


@pytest.mark.integration
def test_runs_outside_the_corpus_are_left_alone(requires_postgres):
    """An operator's own upload in the same workspace is not corpus data."""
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
    """A typo in the slug must not read as an empty, successful sweep."""
    db = _session()
    try:
        _workspace(db)
        with pytest.raises(BackfillCorpusTimestampsError, match="No workspace with slug"):
            backfill_workspace_corpus_timestamps(db, workspace_slug="not-a-workspace")
    finally:
        db.close()
