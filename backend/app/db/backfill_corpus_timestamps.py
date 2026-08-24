r"""Repair absolute timestamps on synthetic corpus runs already loaded in a workspace.

Corpus runs loaded before the loader learned to anchor them (#533) carry a
correct ``run_start_ts_utc`` but nothing else absolute: measurements have
``ts_utc`` NULL, events sit at the loader's old fixed epoch roughly eighteen
months before their run, and phases have no timestamps at all. Reloading the
corpus would fix it, but a thousand runs and six million measurements take hours
to re-ingest, while every value needed here can be derived from the run's own
start: measurements are ``run_start + time_hours``, events keep the spacing they
were generated with, and phases follow their relative hours.

The sweep also repairs the zero-length ``feed`` phase those corpora were
generated with, using the same rule the generator now applies, so an existing
corpus ends up saying what a freshly generated one would say.

Only runs the corpus loader created are touched — an operator's own uploads in
the same workspace are left alone — and each run is committed on its own, so an
interrupted sweep keeps the runs it finished. Re-running writes nothing.

Usage, from the deploy directory on the host::

    docker compose --env-file .env.prod -f docker-compose.base.yml \
        -f docker-compose.prod.yml exec -T backend \
        python -m app.db.backfill_corpus_timestamps --workspace demo-lab --dry-run

Drop ``--dry-run`` to write.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.corpus.manifest import MIN_FEED_PHASE_FRACTION
from app.db.corpus.timestamps import (
    apply_measurement_timestamps,
    count_measurements_needing_timestamps,
    measurement_span_hours,
)
from app.models.domain import ProcessPhase, Run, RunEvent, Workspace

logger = logging.getLogger(__name__)


class BackfillCorpusTimestampsError(RuntimeError):
    """Raised when the sweep cannot run safely."""


@dataclass(frozen=True)
class RunOutcome:
    """What one corpus run needed, or got.

    Attributes:
        run_id: The run swept.
        run_name: Its human-readable name.
        measurements: Measurement rows stamped, or that would be stamped.
        events: Events re-anchored into the run window.
        phases: Phases given start and end timestamps.
        feed_phase_repaired: Whether a zero-length feed phase was given extent.
        run_end_restated: Whether the run's end timestamp moved onto the anchor.
    """

    run_id: UUID
    run_name: str
    measurements: int = 0
    events: int = 0
    phases: int = 0
    feed_phase_repaired: bool = False
    run_end_restated: bool = False

    @property
    def changed(self) -> bool:
        """Whether this run needed anything at all."""
        return bool(
            self.measurements
            or self.events
            or self.phases
            or self.feed_phase_repaired
            or self.run_end_restated
        )


@dataclass(frozen=True)
class BackfillResult:
    """What one sweep found and what it changed.

    Attributes:
        workspace_id: The workspace swept.
        workspace_slug: Its stable slug.
        corpus_runs: Corpus runs found in the workspace.
        unanchored_runs: Corpus runs skipped for having no start timestamp.
        outcomes: Per-run results for the runs that needed a change.
        dry_run: Whether the sweep was a read-only preview.
    """

    workspace_id: UUID
    workspace_slug: str
    corpus_runs: int
    unanchored_runs: int
    outcomes: tuple[RunOutcome, ...]
    dry_run: bool

    @property
    def measurements(self) -> int:
        """Measurement rows stamped across the sweep."""
        return sum(outcome.measurements for outcome in self.outcomes)

    @property
    def events(self) -> int:
        """Events re-anchored across the sweep."""
        return sum(outcome.events for outcome in self.outcomes)

    @property
    def phases(self) -> int:
        """Phases timestamped across the sweep."""
        return sum(outcome.phases for outcome in self.outcomes)

    @property
    def feed_phases_repaired(self) -> int:
        """Zero-length feed phases given extent across the sweep."""
        return sum(1 for outcome in self.outcomes if outcome.feed_phase_repaired)


def _workspace(db: Session, slug: str) -> Workspace:
    """Return the workspace to sweep.

    Raises:
        BackfillCorpusTimestampsError: If no workspace holds the slug.
    """
    workspace = db.query(Workspace).filter(Workspace.slug == slug).first()
    if workspace is None:
        raise BackfillCorpusTimestampsError(
            f"No workspace with slug {slug!r}. List them with "
            "`python -m app.db.operator_database inventory`."
        )
    return workspace


def find_corpus_runs(db: Session, workspace_id: UUID) -> list[Run]:
    """Return the workspace's corpus-loaded runs, oldest first.

    ``corpus_run_key`` in the run metadata is the loader's mark, and the only
    thing that separates a generated run from an operator's own upload.
    """
    return (
        db.query(Run)
        .filter(
            Run.workspace_id == workspace_id,
            Run.run_metadata["corpus_run_key"].astext.isnot(None),
        )
        .order_by(Run.run_start_ts_utc, Run.id)
        .all()
    )


def _reanchor_events(
    db: Session,
    run: Run,
    run_start: datetime,
    *,
    dry_run: bool,
) -> int:
    """Move a run's events onto its start, keeping the spacing they were given.

    Events store absolute timestamps only, so the offsets are recovered from the
    earliest event on the run — inoculation, at t=0 — and replayed onto the run
    start.
    """
    events = [
        event
        for event in db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        if event.event_ts_utc is not None
    ]
    if not events:
        return 0
    first_ts = min(event.event_ts_utc for event in events)
    changed = 0
    for event in events:
        anchored = run_start + (event.event_ts_utc - first_ts)
        if anchored == event.event_ts_utc:
            continue
        changed += 1
        if not dry_run:
            event.event_ts_utc = anchored
            event.timezone = event.timezone or run.timezone
    return changed


def _event_offsets_hours(db: Session, run: Run) -> dict[str, float]:
    """Return each event type's hours from the run's first event."""
    events = [
        event
        for event in db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        if event.event_ts_utc is not None
    ]
    if not events:
        return {}
    first_ts = min(event.event_ts_utc for event in events)
    return {
        event.event_type: (event.event_ts_utc - first_ts).total_seconds() / 3600.0
        for event in events
    }


def _repair_feed_phase(
    db: Session,
    run: Run,
    phases: list[ProcessPhase],
    *,
    dry_run: bool,
) -> bool:
    """Give a zero-length feed phase extent, as the generator now does.

    The feed phase runs from feed start to the production transition, so a
    corpus generated with production starting at feed start left it empty. The
    transition moves to induction when the run has a later one, and otherwise to
    a minimum feed ramp.
    """
    by_type = {phase.phase_type: phase for phase in phases}
    feed = by_type.get("feed")
    production = by_type.get("production")
    if feed is None or production is None:
        return False
    if feed.start_time_hours is None or feed.end_time_hours is None:
        return False
    if feed.end_time_hours > feed.start_time_hours:
        return False
    harvest_h = production.end_time_hours
    if harvest_h is None or harvest_h <= feed.start_time_hours:
        return False
    induction_h = _event_offsets_hours(db, run).get("induction")
    if induction_h is not None and induction_h > feed.start_time_hours:
        transition_h = min(induction_h, harvest_h)
    else:
        transition_h = min(
            feed.start_time_hours + MIN_FEED_PHASE_FRACTION * harvest_h,
            harvest_h,
        )
    if not dry_run:
        feed.end_time_hours = round(transition_h, 3)
        production.start_time_hours = round(transition_h, 3)
    return True


def _timestamp_phases(
    phases: list[ProcessPhase],
    run_start: datetime,
    *,
    dry_run: bool,
) -> int:
    """Fill phase start and end timestamps from their relative hours."""
    changed = 0
    for phase in phases:
        if phase.start_time_hours is None or phase.end_time_hours is None:
            continue
        start_ts = run_start + timedelta(hours=float(phase.start_time_hours))
        end_ts = run_start + timedelta(hours=float(phase.end_time_hours))
        if phase.start_ts_utc == start_ts and phase.end_ts_utc == end_ts:
            continue
        changed += 1
        if not dry_run:
            phase.start_ts_utc = start_ts
            phase.end_ts_utc = end_ts
    return changed


def _restate_run_end(db: Session, run: Run, run_start: datetime, *, dry_run: bool) -> bool:
    """Put the run's end back on its own anchor plus the measured span."""
    span_hours = measurement_span_hours(db, run_id=run.id)
    if span_hours is None:
        return False
    run_end = run_start + timedelta(hours=float(span_hours))
    if run.run_end_ts_utc == run_end:
        return False
    if not dry_run:
        run.run_end_ts_utc = run_end
    return True


def backfill_run_timestamps(db: Session, run: Run, *, dry_run: bool = False) -> RunOutcome:
    """Derive every absolute timestamp on one corpus run from its start.

    Args:
        db: An open session. The caller decides when to commit.
        run: A corpus run with a non-NULL ``run_start_ts_utc``.
        dry_run: Count what would change and write nothing.

    Returns:
        What the run needed, or got.
    """
    run_start = run.run_start_ts_utc
    assert run_start is not None, "caller must skip runs without a start timestamp"
    events = _reanchor_events(db, run, run_start, dry_run=dry_run)
    phases = db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
    feed_repaired = _repair_feed_phase(db, run, phases, dry_run=dry_run)
    # Dry runs leave the repaired hours unwritten, so the phase timestamps they
    # report are the ones the un-repaired hours imply; the counts still match.
    phase_count = _timestamp_phases(phases, run_start, dry_run=dry_run)
    if dry_run:
        measurements = count_measurements_needing_timestamps(
            db,
            run_id=run.id,
            run_start=run_start,
        )
    else:
        measurements = apply_measurement_timestamps(
            db,
            run_id=run.id,
            run_start=run_start,
            timezone_name=run.timezone,
        )
    run_end_restated = _restate_run_end(db, run, run_start, dry_run=dry_run)
    return RunOutcome(
        run_id=run.id,
        run_name=run.name,
        measurements=measurements,
        events=events,
        phases=phase_count,
        feed_phase_repaired=feed_repaired,
        run_end_restated=run_end_restated,
    )


def backfill_workspace_corpus_timestamps(
    db: Session,
    *,
    workspace_slug: str,
    dry_run: bool = False,
) -> BackfillResult:
    """Repair absolute timestamps on every corpus run in one workspace.

    Args:
        db: An open session. This function commits it, once per changed run.
        workspace_slug: Slug of the workspace to sweep.
        dry_run: Report what would change and write nothing.

    Returns:
        What was found and what was written.

    Raises:
        BackfillCorpusTimestampsError: If the workspace does not exist.
    """
    workspace = _workspace(db, workspace_slug)
    runs = find_corpus_runs(db, workspace.id)
    outcomes: list[RunOutcome] = []
    unanchored = 0
    for run in runs:
        if run.run_start_ts_utc is None:
            # Nothing local can place this run on the calendar; a reload can.
            unanchored += 1
            logger.warning("Run %s has no start timestamp; skipping", run.id)
            continue
        outcome = backfill_run_timestamps(db, run, dry_run=dry_run)
        if dry_run:
            db.rollback()
        elif outcome.changed:
            db.commit()
        else:
            db.rollback()
        if outcome.changed:
            outcomes.append(outcome)
    return BackfillResult(
        workspace_id=workspace.id,
        workspace_slug=workspace_slug,
        corpus_runs=len(runs),
        unanchored_runs=unanchored,
        outcomes=tuple(outcomes),
        dry_run=dry_run,
    )


def _report(result: BackfillResult) -> None:
    """Print one sweep in the shape an operator reads at the terminal."""
    verb = "would repair" if result.dry_run else "repaired"
    print(
        f"Workspace {result.workspace_slug!r} ({result.workspace_id}): "
        f"{result.corpus_runs} corpus run(s), {len(result.outcomes)} {verb}"
    )
    print(f"  measurements stamped: {result.measurements}")
    print(f"  events re-anchored: {result.events}")
    print(f"  phases timestamped: {result.phases}")
    print(f"  zero-length feed phases repaired: {result.feed_phases_repaired}")
    if result.unanchored_runs:
        print(f"  runs skipped with no start timestamp: {result.unanchored_runs}")
    if result.dry_run:
        print("(dry-run mode - no changes made)")


def main() -> int:
    """Sweep one workspace's corpus runs from the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--workspace",
        required=True,
        help="Slug of the workspace to sweep, e.g. demo-lab",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be repaired and write nothing",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        result = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=args.workspace,
            dry_run=args.dry_run,
        )
    except BackfillCorpusTimestampsError as exc:
        db.rollback()
        parser.error(str(exc))
    finally:
        db.close()

    _report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
