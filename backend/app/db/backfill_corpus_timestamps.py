"""Repair absolute timestamps on corpus runs already loaded in a workspace (#533, #547).

Measurements become ``origin + time_hours``, events keep their generated
spacing, phases and samples follow their relative hours, and a zero-length feed
phase is given extent. ``--rebase-starts --manifest PATH`` declares each manifest origin
through the same service as the run API. Only loader-created runs are touched,
each run commits on its own, and re-running writes nothing.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.elapsed import elapsed_hours
from app.db.corpus.manifest import MIN_FEED_PHASE_FRACTION
from app.db.corpus.timestamps import count_measurements_needing_timestamps
from app.models.domain import (
    CorpusLoad,
    ProcessPhase,
    Run,
    RunEvent,
    RunOriginKind,
    Sample,
    Workspace,
)
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_temporal_boundaries import declare_run_origin

logger = logging.getLogger(__name__)


class BackfillCorpusTimestampsError(RuntimeError):
    """Raised when the sweep cannot run safely."""


@dataclass(frozen=True)
class RunOutcome:
    """Rows one corpus run needed, or got: counts per kind plus which repairs applied."""

    run_id: UUID
    run_name: str
    measurements: int = 0
    events: int = 0
    phases: int = 0
    samples: int = 0
    feed_phase_repaired: bool = False
    origin_declared: bool = False

    @property
    def changed(self) -> bool:
        """Whether this run needed anything at all."""
        return bool(
            self.measurements
            or self.events
            or self.phases
            or self.samples
            or self.feed_phase_repaired
            or self.origin_declared
        )


@dataclass(frozen=True)
class BackfillResult:
    """What one sweep found and changed; ``timeline_epoch`` is None unless origins were declared."""

    workspace_id: UUID
    workspace_slug: str
    corpus_runs: int
    unanchored_runs: int
    outcomes: tuple[RunOutcome, ...]
    dry_run: bool
    timeline_epoch: datetime | None = None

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
    def samples(self) -> int:
        """Samples re-anchored across the sweep."""
        return sum(outcome.samples for outcome in self.outcomes)

    @property
    def feed_phases_repaired(self) -> int:
        """Zero-length feed phases given extent across the sweep."""
        return sum(1 for outcome in self.outcomes if outcome.feed_phase_repaired)

    @property
    def origins_declared(self) -> int:
        """Run origins declared from the corpus timeline across the sweep."""
        return sum(1 for outcome in self.outcomes if outcome.origin_declared)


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
    """Return the workspace's runs whose metadata carries ``corpus_run_key``, oldest first."""
    return (
        db.query(Run)
        .filter(
            Run.workspace_id == workspace_id,
            Run.run_metadata["corpus_run_key"].astext.isnot(None),
        )
        .order_by(Run.origin_ts_utc, Run.id)
        .all()
    )


def _reanchor_events(
    db: Session,
    run: Run,
    origin_ts_utc: datetime,
    *,
    dry_run: bool,
) -> int:
    """Move a run's events onto its start, keeping their spacing from the earliest event (t=0)."""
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
        anchored = origin_ts_utc + (event.event_ts_utc - first_ts)
        if anchored == event.event_ts_utc:
            continue
        changed += 1
        if not dry_run:
            event.event_ts_utc = anchored
            event.timezone = event.timezone or run.timezone
    return changed


def _reanchor_samples(
    db: Session,
    run: Run,
    origin_ts_utc: datetime,
    *,
    dry_run: bool,
) -> int:
    """Put a run's samples back on the origin their relative hours were measured from."""
    changed = 0
    for sample in db.query(Sample).filter(Sample.run_id == run.id).all():
        if sample.sample_time_hours is None:
            continue
        anchored = origin_ts_utc + timedelta(hours=float(sample.sample_time_hours))
        if sample.sample_ts_utc == anchored:
            continue
        changed += 1
        if not dry_run:
            sample.sample_ts_utc = anchored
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
        event.event_type: elapsed_hours(event.event_ts_utc, first_ts)
        for event in events
    }


def _repair_feed_phase(
    db: Session,
    run: Run,
    phases: list[ProcessPhase],
    *,
    dry_run: bool,
) -> bool:
    """Extend a zero-length feed phase to induction when the run has one, else to a minimum ramp."""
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
    origin_ts_utc: datetime,
    *,
    dry_run: bool,
) -> int:
    """Fill phase start and end timestamps from their relative hours."""
    changed = 0
    for phase in phases:
        if phase.start_time_hours is None or phase.end_time_hours is None:
            continue
        start_ts = origin_ts_utc + timedelta(hours=float(phase.start_time_hours))
        end_ts = origin_ts_utc + timedelta(hours=float(phase.end_time_hours))
        if phase.start_ts_utc == start_ts and phase.end_ts_utc == end_ts:
            continue
        changed += 1
        if not dry_run:
            phase.start_ts_utc = start_ts
            phase.end_ts_utc = end_ts
    return changed


def backfill_run_timestamps(
    db: Session,
    run: Run,
    *,
    origin_ts_utc: datetime | None = None,
    dry_run: bool = False,
) -> RunOutcome:
    """Put one corpus run's whole clock back on its origin; the caller commits.

    Events, phases and samples are re-anchored before the origin is declared, so
    the declaration finds the absolute times it is about to make elapsed hours
    from already consistent with the relative hours the corpus generated.
    ``origin_ts_utc`` defaults to the run's persisted origin.
    """
    origin = origin_ts_utc or run.origin_ts_utc
    assert origin is not None, "caller must skip runs without an origin"
    measurements = count_measurements_needing_timestamps(
        db,
        run_id=run.id,
        origin_ts_utc=origin,
    )
    events = _reanchor_events(db, run, origin, dry_run=dry_run)
    phases = db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
    feed_repaired = _repair_feed_phase(db, run, phases, dry_run=dry_run)
    phase_count = _timestamp_phases(phases, origin, dry_run=dry_run)
    sample_count = _reanchor_samples(db, run, origin, dry_run=dry_run)
    if not dry_run:
        declare_run_origin(db, run, origin)
    return RunOutcome(
        run_id=run.id,
        run_name=run.name,
        measurements=measurements,
        events=events,
        phases=phase_count,
        samples=sample_count,
        feed_phase_repaired=feed_repaired,
    )


def rebase_run_timestamps(
    db: Session,
    run: Run,
    *,
    origin_ts_utc: datetime,
    dry_run: bool = False,
) -> RunOutcome:
    """Move one corpus run onto the manifest origin and restate it; the caller commits."""
    moved = (
        run.origin_ts_utc != origin_ts_utc
        or run.origin_kind != RunOriginKind.DECLARED
    )
    outcome = backfill_run_timestamps(
        db,
        run,
        origin_ts_utc=origin_ts_utc,
        dry_run=dry_run,
    )
    return replace(outcome, origin_declared=moved)


@dataclass(frozen=True)
class _RebasePlan:
    """Absolute t=0 per ``corpus_run_key`` for a workspace's corpus runs, and the epoch."""

    epoch: datetime
    origins: dict[str, datetime]


def _corpus_run_key(run: Run) -> str:
    """Return the loader's mark on a run found by :func:`find_corpus_runs`."""
    key = (run.run_metadata or {}).get("corpus_run_key")
    assert key, "find_corpus_runs only returns runs carrying a corpus_run_key"
    return str(key)


def _load_ledger(db: Session, *, workspace_id: UUID, corpus_name: str) -> CorpusLoad:
    """Return the workspace's ledger row for one corpus.

    Raises:
        BackfillCorpusTimestampsError: If the workspace never loaded that corpus.
    """
    ledger = (
        db.query(CorpusLoad)
        .filter(
            CorpusLoad.workspace_id == workspace_id,
            CorpusLoad.corpus_name == corpus_name,
        )
        .one_or_none()
    )
    if ledger is None:
        raise BackfillCorpusTimestampsError(
            f"Workspace {workspace_id} has no load ledger for corpus {corpus_name!r}. "
            "Rebasing needs the ledger's creation time as the timeline anchor; "
            "check that --manifest names the corpus this workspace was loaded from."
        )
    return ledger


def _rebase_plan(
    db: Session,
    *,
    workspace: Workspace,
    manifest_path: Path,
    runs: list[Run],
) -> _RebasePlan:
    """Place every corpus run in the workspace on the manifest's timeline.

    Raises:
        BackfillCorpusTimestampsError: If the manifest is unreadable, names a
            corpus the workspace never loaded, disagrees with the ledger's
            fingerprint, or omits a corpus run the workspace holds.
    """
    from app.db.corpus.loader import corpus_timeline, read_manifest

    try:
        entries = read_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        raise BackfillCorpusTimestampsError(
            f"Manifest {manifest_path} is not readable as a corpus manifest: {exc}"
        ) from None
    first = entries[0]
    ledger = _load_ledger(db, workspace_id=workspace.id, corpus_name=first["corpus_name"])
    if ledger.corpus_fingerprint != first["corpus_fingerprint"]:
        raise BackfillCorpusTimestampsError(
            f"Manifest {manifest_path} is not the corpus loaded into "
            f"{workspace.slug!r}: manifest fingerprint {first['corpus_fingerprint']}, "
            f"ledger fingerprint {ledger.corpus_fingerprint}. Rebasing from a "
            "different generation would move the runs to the wrong dates."
        )
    timeline = corpus_timeline(entries, ledger.created_at)
    origins = {entry["corpus_run_key"]: timeline.run_start(entry) for entry in entries}
    unknown = sorted({_corpus_run_key(run) for run in runs} - origins.keys())
    if unknown:
        raise BackfillCorpusTimestampsError(
            f"{len(unknown)} corpus run(s) in {workspace.slug!r} are not in "
            f"{manifest_path}, starting with {unknown[0]!r}. The manifest must "
            "describe every corpus run in the workspace."
        )
    return _RebasePlan(epoch=timeline.epoch, origins=origins)


def backfill_workspace_corpus_timestamps(
    db: Session,
    *,
    workspace_slug: str,
    dry_run: bool = False,
    manifest_path: Path | None = None,
) -> BackfillResult:
    """Repair absolute timestamps on every corpus run in one workspace, committing per changed run.

    With ``manifest_path`` each run declares the origin the manifest and load
    ledger imply; runs with no persisted origin are skipped without it
    and repaired with it.

    Raises:
        BackfillCorpusTimestampsError: If the workspace does not exist, or the
            manifest is not the one the workspace was loaded from.
    """
    workspace = _workspace(db, workspace_slug)
    runs = find_corpus_runs(db, workspace.id)
    plan = (
        None
        if manifest_path is None
        else _rebase_plan(db, workspace=workspace, manifest_path=manifest_path, runs=runs)
    )
    outcomes: list[RunOutcome] = []
    unanchored = 0
    for run in runs:
        if plan is not None:
            outcome = rebase_run_timestamps(
                db,
                run,
                origin_ts_utc=plan.origins[_corpus_run_key(run)],
                dry_run=dry_run,
            )
        elif run.origin_ts_utc is None:
            unanchored += 1
            logger.warning("Run %s has no origin; skipping", run.id)
            continue
        else:
            outcome = backfill_run_timestamps(db, run, dry_run=dry_run)
        if dry_run:
            db.rollback()
        elif outcome.changed:
            bump_run_data_revisions(
                db,
                workspace_id=workspace.id,
                run_ids=[run.id],
            )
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
        timeline_epoch=None if plan is None else plan.epoch,
    )


def _report(result: BackfillResult) -> None:
    """Print one sweep in the shape an operator reads at the terminal."""
    verb = "would repair" if result.dry_run else "repaired"
    print(
        f"Workspace {result.workspace_slug!r} ({result.workspace_id}): "
        f"{result.corpus_runs} corpus run(s), {len(result.outcomes)} {verb}"
    )
    print(f"  measurements projected: {result.measurements}")
    print(f"  events re-anchored: {result.events}")
    print(f"  phases timestamped: {result.phases}")
    print(f"  samples re-anchored: {result.samples}")
    print(f"  zero-length feed phases repaired: {result.feed_phases_repaired}")
    if result.timeline_epoch is not None:
        print(f"  corpus timeline day zero: {result.timeline_epoch.isoformat()}")
        print(f"  run origins declared: {result.origins_declared}")
    if result.unanchored_runs:
        print(f"  runs skipped with no origin: {result.unanchored_runs}")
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
    parser.add_argument(
        "--rebase-starts",
        action="store_true",
        help=(
            "Declare each run's origin from the corpus timeline the manifest "
            "and the load ledger imply; requires --manifest"
        ),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Path to the corpus manifest.jsonl the workspace was loaded from",
    )
    args = parser.parse_args()
    if args.rebase_starts and args.manifest is None:
        parser.error("--rebase-starts needs --manifest: the run offsets live only there")
    if args.manifest is not None and not args.rebase_starts:
        parser.error("--manifest is only read with --rebase-starts")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        result = backfill_workspace_corpus_timestamps(
            db,
            workspace_slug=args.workspace,
            dry_run=args.dry_run,
            manifest_path=args.manifest if args.rebase_starts else None,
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
