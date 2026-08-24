r"""Load a generated synthetic corpus into one workspace, from inside the container.

The database half of the large demo corpus, and the only half that can run on
the deploy host: the corpus files are far too large to push through
``POST /api/upload`` one at a time, so they are copied onto the box and read
from a read-only bind mount at ``/corpus``
(``docker-compose.prod.yml``, host ``/srv/fermplot/corpus``). The generator that
*produces* a corpus stays in ``backend/scripts`` and never ships in the image;
:mod:`app.db.corpus.loader` is the shipped loading half this module drives.

``app.db.seed_demo_corpus --profile company-full`` generates, copies, and then
calls this over ``ssh``. Run it on its own to resume an interrupted load, or to
load a corpus that is already on the box::

    docker compose --env-file .env.prod -f docker-compose.base.yml \\
        -f docker-compose.prod.yml exec -T backend \\
        python -m app.db.load_demo_corpus \\
        --manifest /corpus/company_history_1k/manifest.jsonl \\
        --workspace demo-lab --actor sophie

Prerequisites, both of which fail loudly rather than half-loading: the target
workspace must exist and be active (``app.db.ensure_demo_workspace``), and the
global metric catalog must be seeded so the corpus's measurements resolve to
metrics. ``docker-entrypoint.sh`` seeds the catalog on every start, so the
second is normally already true; the check stays because a load that writes
runs with no measurements is worse than one that refuses.

Re-running is how a partial load finishes: every entry is recorded in the
``corpus_loads`` ledger, an already-loaded run is skipped after its checksums
are re-verified, and a failed entry is retried. ``--dry-run`` validates the
manifest, every artifact checksum, and the metric catalog without writing.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.corpus.loader import (
    CorpusLoadSummary,
    MetricCatalogNotReadyError,
    load_corpus,
    read_manifest,
)
from app.db.corpus.workspace import resolve_workspace
from app.models.domain import CorpusLoad, CorpusLoadItem, Workspace

DEFAULT_TIMEZONE = "America/Los_Angeles"
# A 1,000-run corpus goes through the full ingestion pipeline one run at a time,
# so the operator needs to see it moving. Every 25 runs is roughly a line a
# minute on the deploy host.
DEFAULT_PROGRESS_EVERY = 25
ACTIVE_STATUS = "active"
METRIC_SEED_COMMAND = "python -m app.db.seeds.runner metrics"


class DemoCorpusLoadError(RuntimeError):
    """Raised when the corpus cannot be loaded and nothing should be written."""


@dataclass(frozen=True)
class CorpusInventory:
    """What one invocation is about to do, printed before it does it.

    Attributes:
        manifest_path: The manifest that was read.
        corpus_name: Corpus identity shared by every manifest entry.
        corpus_fingerprint: Canonical digest over the whole manifest.
        generator_revision: Generator that produced the corpus.
        entry_count: Runs in the manifest.
        expected_measurement_count: Declared measurement total, or ``None`` when
            any entry omits its count.
        selected_count: Runs this invocation will consider, after ``--limit``.
        workspace_slug: Target workspace slug.
        workspace_id: Target workspace id.
        already_completed: Ledger entries already loaded and verifiable.
        previously_failed: Ledger entries a previous run left failed.
        never_attempted: Ledger entries never started, plus entries with no
            ledger row yet.
    """

    manifest_path: Path
    corpus_name: str
    corpus_fingerprint: str
    generator_revision: str
    entry_count: int
    expected_measurement_count: int | None
    selected_count: int
    workspace_slug: str
    workspace_id: UUID
    already_completed: int
    previously_failed: int
    never_attempted: int

    @property
    def is_resume(self) -> bool:
        """Whether a previous load of this corpus left work behind."""
        return self.already_completed > 0 or self.previously_failed > 0

    def lines(self) -> list[str]:
        """Return the operator-facing inventory, one line per fact."""
        measurements = (
            f"{self.expected_measurement_count:,}"
            if self.expected_measurement_count is not None
            else "not declared"
        )
        return [
            f"manifest:      {self.manifest_path}",
            f"corpus:        {self.corpus_name} ({self.generator_revision})",
            f"fingerprint:   {self.corpus_fingerprint}",
            f"workspace:     {self.workspace_slug} ({self.workspace_id})",
            f"runs:          {self.entry_count:,} in the manifest, "
            f"{self.selected_count:,} selected",
            f"measurements:  {measurements}",
            f"ledger:        {self.already_completed:,} already loaded, "
            f"{self.previously_failed:,} failed, {self.never_attempted:,} not started",
        ]


def _require_active_workspace(db: Session, selector: str) -> Workspace:
    """Resolve the target workspace and refuse anything but an active one.

    Any active workspace is allowed: this runs on a deployment, where the demo
    workspace is an ordinary workspace and there are no development personas.

    Raises:
        DemoCorpusLoadError: If no workspace carries that slug or id, or the one
            that does is archived, quarantined, or otherwise not active — those
            are invisible to every read path, so a load into one would produce
            runs nobody can ever see.
    """
    try:
        workspace = resolve_workspace(db, selector)
    except ValueError as exc:
        raise DemoCorpusLoadError(
            f"{exc}. Create it first with `python -m app.db.ensure_demo_workspace`."
        ) from None
    if workspace.status != ACTIVE_STATUS:
        raise DemoCorpusLoadError(
            f"Workspace {workspace.slug!r} has status {workspace.status!r}, not "
            f"{ACTIVE_STATUS!r}. A load into it would be invisible to every read path; "
            "reactivate it deliberately, or pass a different --workspace."
        )
    return workspace


def build_inventory(
    db: Session,
    manifest_path: Path,
    workspace: Workspace,
    *,
    limit: int | None = None,
) -> CorpusInventory:
    """Describe the pending load without validating artifacts or writing rows.

    Deliberately cheaper than a dry run: it reads the manifest and the ledger
    only, so a 1,000-run corpus is described in a moment rather than after every
    CSV has been re-parsed.

    Args:
        db: An open session; nothing is written.
        manifest_path: Path to the corpus ``manifest.jsonl``.
        workspace: The resolved, active target workspace.
        limit: The ``--limit`` value, if any.

    Returns:
        The inventory printed before the load starts.

    Raises:
        DemoCorpusLoadError: If the manifest is missing or does not validate.
    """
    if not manifest_path.is_file():
        raise DemoCorpusLoadError(
            f"No manifest at {manifest_path}. Inside the container the corpus is the "
            "read-only /corpus mount; check that the host directory was populated and "
            "that the compose overlay is in use."
        )
    try:
        entries = read_manifest(manifest_path)
    except (ValueError, FileNotFoundError) as exc:
        raise DemoCorpusLoadError(f"Manifest {manifest_path} is not loadable: {exc}") from None

    first = entries[0]
    counts = [entry.get("expected_measurement_count") for entry in entries]
    expected_measurements = None if any(count is None for count in counts) else sum(counts)
    selected = len(entries) if limit is None else min(limit, len(entries))

    completed = failed = 0
    ledger = (
        db.query(CorpusLoad)
        .filter(
            CorpusLoad.workspace_id == workspace.id,
            CorpusLoad.corpus_name == first["corpus_name"],
        )
        .one_or_none()
    )
    if ledger is not None:
        completed = (
            db.query(CorpusLoadItem)
            .filter(
                CorpusLoadItem.corpus_load_id == ledger.id,
                CorpusLoadItem.status == "completed",
            )
            .count()
        )
        failed = (
            db.query(CorpusLoadItem)
            .filter(
                CorpusLoadItem.corpus_load_id == ledger.id,
                CorpusLoadItem.status == "failed",
            )
            .count()
        )
    return CorpusInventory(
        manifest_path=manifest_path,
        corpus_name=first["corpus_name"],
        corpus_fingerprint=first["corpus_fingerprint"],
        generator_revision=first["generator_revision"],
        entry_count=len(entries),
        expected_measurement_count=expected_measurements,
        selected_count=selected,
        workspace_slug=workspace.slug,
        workspace_id=workspace.id,
        already_completed=completed,
        previously_failed=failed,
        never_attempted=max(len(entries) - completed - failed, 0),
    )


def _format_duration(seconds: float) -> str:
    """Return whole seconds as ``H:MM:SS``."""
    total = int(seconds)
    return f"{total // 3600}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def _progress_printer(
    *,
    every: int,
    stream: TextIO,
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[int, int, CorpusLoadSummary], None]:
    """Return a loader progress hook that prints at most one line per ``every``.

    The first and last entries always print, so a short load still shows that it
    ran and a long one always ends on a full line.
    """
    started = clock()

    def report(processed: int, total: int, summary: CorpusLoadSummary) -> None:
        if not (processed == 1 or processed == total or (every > 0 and processed % every == 0)):
            return
        elapsed = clock() - started
        remaining = ""
        if processed and processed < total:
            projected = elapsed / processed * (total - processed)
            remaining = f" eta={_format_duration(projected)}"
        print(
            f"  {processed:>6,}/{total:,} runs  "
            f"created={summary.created} adopted={summary.adopted} "
            f"skipped={summary.skipped} failed={summary.failed}  "
            f"elapsed={_format_duration(elapsed)}{remaining}",
            file=stream,
            flush=True,
        )

    return report


def load_demo_corpus(
    db: Session,
    *,
    manifest_path: Path,
    workspace_selector: str,
    actor: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    dry_run: bool = False,
    limit: int | None = None,
    progress_every: int = DEFAULT_PROGRESS_EVERY,
    stream: TextIO | None = None,
) -> CorpusLoadSummary:
    """Print the inventory, then load or validate the corpus.

    Args:
        db: An open session. The loader commits it once per manifest entry.
        manifest_path: Path to the corpus ``manifest.jsonl``.
        workspace_selector: Target workspace slug or UUID.
        actor: Operator or automation label recorded on generated records.
        timezone_name: IANA zone stored on the runs and their events.
        dry_run: Validate everything and write nothing.
        limit: Load only the first N manifest entries.
        progress_every: Print a progress line every N entries.
        stream: Where the inventory and progress go; defaults to stdout.

    Returns:
        The loader's summary. A non-empty ``errors`` list means the ledger was
        left resumable and the caller must exit non-zero.

    Raises:
        DemoCorpusLoadError: If the target, the manifest, or the metric catalog
            makes the load impossible. Nothing has been written when it raises.
    """
    out = sys.stdout if stream is None else stream
    if not actor.strip():
        raise DemoCorpusLoadError("--actor must be a non-blank label.")
    workspace = _require_active_workspace(db, workspace_selector)
    inventory = build_inventory(db, manifest_path, workspace, limit=limit)
    verb = "Validating" if dry_run else ("Resuming" if inventory.is_resume else "Loading")
    print(f"{verb} demo corpus:", file=out)
    for line in inventory.lines():
        print(f"  {line}", file=out)
    print(file=out, flush=True)

    try:
        return load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor=actor,
            timezone_name=timezone_name,
            dry_run=dry_run,
            limit=limit,
            progress_hook=None if dry_run else _progress_printer(every=progress_every, stream=out),
        )
    except MetricCatalogNotReadyError as exc:
        raise DemoCorpusLoadError(
            f"{exc}\n"
            "The global metric catalog is seeded separately from the corpus, and a "
            "deployment does not seed it on start. Run "
            f"`{METRIC_SEED_COMMAND}` in this container first, then re-run this command."
        ) from None
    except (ValueError, RuntimeError) as exc:
        raise DemoCorpusLoadError(str(exc)) from None


def _summary_line(summary: CorpusLoadSummary, *, dry_run: bool) -> str:
    """Return the one-line result the operator reads and pastes into a log."""
    return (
        f"{'validated' if dry_run else 'loaded'} {summary.corpus_name}: "
        f"created={summary.created} adopted={summary.adopted} "
        f"skipped={summary.skipped} failed={summary.failed} "
        f"expected={summary.expected} "
        f"expected_measurements={summary.expected_measurements} "
        f"generator_revision={summary.generator_revision} "
        f"corpus_fingerprint={summary.corpus_fingerprint}"
    )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the operator-facing command line."""
    parser = argparse.ArgumentParser(
        description="Load a generated synthetic corpus into one active workspace."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to the corpus manifest.jsonl, e.g. /corpus/company_history_1k/manifest.jsonl",
    )
    parser.add_argument("--workspace", required=True, help="Target workspace slug or UUID")
    parser.add_argument(
        "--actor",
        required=True,
        help="Operator or automation label recorded on generated records",
    )
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Load only the first N manifest entries; the ledger stays resumable",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=DEFAULT_PROGRESS_EVERY,
        help="Print a progress line every N runs (0 prints only the first and last)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the manifest, the artifacts, and the metric catalog; write nothing",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Load the demo corpus from the command line.

    Returns:
        ``0`` when every selected entry is loaded or already present, ``1`` when
        some entry failed — the ledger is resumable, so re-running is the fix —
        and ``2`` when the load could not be attempted at all.
    """
    args = _parse_args(argv)

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        summary = load_demo_corpus(
            db,
            manifest_path=args.manifest.resolve(),
            workspace_selector=args.workspace,
            actor=args.actor,
            timezone_name=args.timezone,
            dry_run=args.dry_run,
            limit=args.limit,
            progress_every=args.progress_every,
        )
    except DemoCorpusLoadError as exc:
        db.rollback()
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    print(_summary_line(summary, dry_run=args.dry_run))
    if summary.errors:
        for error in summary.errors[:20]:
            print(f"  failed: {error}", file=sys.stderr)
        if len(summary.errors) > 20:
            print(f"  ... and {len(summary.errors) - 20} more", file=sys.stderr)
        print(
            f"{summary.failed} of {summary.expected} runs failed. The ledger is resumable: "
            "fix the cause and re-run this exact command.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
