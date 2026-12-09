"""Load a generated synthetic corpus from ``/corpus`` into one workspace, from inside the container.

Operator entrypoint for :mod:`app.db.corpus.loader`; ``app.db.seed_demo_corpus
--profile company-full`` calls it over ``ssh``. Requires an active target
workspace and a seeded metric catalog. Re-running resumes from the
``corpus_loads`` ledger; ``--dry-run`` validates without writing. ``--replace``
loads a regenerated corpus over a different one through
:mod:`app.db.corpus.replace`.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TextIO
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.db.corpus.load_ledger import expected_measurement_total
from app.db.corpus.loader import (
    CorpusLoadSummary,
    MetricCatalogNotReadyError,
    load_corpus,
    read_manifest,
)
from app.db.corpus.replace import CorpusReplacementRefused, retire_for_replacement
from app.db.corpus.workspace import resolve_workspace
from app.db.ensure_demo_author import DemoAuthorError, resolve_demo_author
from app.models.domain import CorpusLoad, CorpusLoadItem, Workspace
from app.services.audit_context import AuditContext

DEFAULT_TIMEZONE = "America/Los_Angeles"
DEFAULT_PROGRESS_EVERY = 25
ACTIVE_STATUS = "active"
METRIC_SEED_COMMAND = "python -m app.db.seeds.runner metrics"


class DemoCorpusLoadError(RuntimeError):
    """Raised when the corpus cannot be loaded and nothing should be written."""


@dataclass(frozen=True)
class CorpusInventory:
    """What one invocation is about to do, printed before it does it."""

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
            (
                f"runs:          {self.entry_count:,} in the manifest, "
                f"{self.selected_count:,} selected"
            ),
            f"measurements:  {measurements}",
            (
                f"ledger:        {self.already_completed:,} already loaded, "
                f"{self.previously_failed:,} failed, {self.never_attempted:,} not started"
            ),
        ]


def _require_active_workspace(db: Session, selector: str) -> Workspace:
    """Resolve the target workspace and refuse anything but an active one.

    Raises:
        DemoCorpusLoadError: If no workspace carries that slug or id, or it is
            not active (inactive workspaces are invisible to every read path).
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
    """Describe the pending load from the manifest and ledger only; no artifact checks, no writes.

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
    expected_measurements = expected_measurement_total(entries)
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
    """Return a loader progress hook that prints every ``every`` entries plus the first and last."""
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


def _validate_before_retiring(
    db: Session,
    manifest_path: Path,
    workspace: Workspace,
    audit: AuditContext,
    timezone_name: str,
    limit: int | None,
) -> None:
    """Check the manifest, its artifacts and the metric catalog before a workspace is retired.

    Raises:
        DemoCorpusLoadError: If the corpus could not load; nothing has been written.
    """
    try:
        load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor=audit.actor_name,
            principal_id=audit.principal_id,
            timezone_name=timezone_name,
            dry_run=True,
            limit=limit,
        )
    except MetricCatalogNotReadyError as exc:
        raise DemoCorpusLoadError(f"{exc}\nRun `{METRIC_SEED_COMMAND}` first.") from None
    except (ValueError, RuntimeError) as exc:
        raise DemoCorpusLoadError(str(exc)) from None


def load_demo_corpus(
    db: Session,
    *,
    manifest_path: Path,
    workspace_selector: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    dry_run: bool = False,
    limit: int | None = None,
    progress_every: int = DEFAULT_PROGRESS_EVERY,
    stream: TextIO | None = None,
    replace: bool = False,
    retire_user_content: bool = False,
    today: date | None = None,
) -> CorpusLoadSummary:
    """Print the inventory, then load or validate the corpus; the loader commits once per entry.

    Returns:
        The loader's summary. A non-empty ``errors`` list means the ledger was
        left resumable and the caller must exit non-zero.

    Raises:
        DemoCorpusLoadError: If the target, the manifest, or the metric catalog
            makes the load impossible; nothing has been written.
    """
    out = sys.stdout if stream is None else stream
    workspace = _require_active_workspace(db, workspace_selector)
    try:
        author = resolve_demo_author(db, workspace)
    except DemoAuthorError as exc:
        raise DemoCorpusLoadError(str(exc)) from None
    audit = AuditContext(actor_name=author.display_name, source="system", principal_id=author.id)
    inventory = build_inventory(db, manifest_path, workspace, limit=limit)
    if replace:
        replacement_audit = AuditContext(actor_name="load_demo_corpus", source="system")
        if dry_run:
            audit = replacement_audit
        else:
            _validate_before_retiring(
                db, manifest_path, workspace, replacement_audit, timezone_name, limit
            )
        try:
            retirement = retire_for_replacement(
                db,
                workspace,
                corpus_name=inventory.corpus_name,
                corpus_fingerprint=inventory.corpus_fingerprint,
                audit=replacement_audit,
                today=today or utc_now().date(),
                dry_run=dry_run,
                retire_user_content=retire_user_content,
            )
        except CorpusReplacementRefused as exc:
            raise DemoCorpusLoadError(str(exc)) from None
        if retirement is not None:
            print("Replacing the workspace's corpus:", file=out)
            for line in retirement.lines():
                print(f"  {line}", file=out)
            print(file=out, flush=True)
            if not dry_run:
                workspace = _require_active_workspace(db, str(retirement.replacement_workspace_id))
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
            actor=audit.actor_name,
            principal_id=audit.principal_id,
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
    parser.add_argument(
        "--replace",
        action="store_true",
        help=(
            "When the workspace holds this corpus with a different fingerprint, archive the "
            "workspace as <slug>-retired-<date> and load into a fresh workspace that takes "
            "its slug, name and members"
        ),
    )
    parser.add_argument(
        "--retire-user-content",
        action="store_true",
        help="With --replace, archive runs, boards and artifacts no corpus load created too",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Load the demo corpus from the command line.

    Returns:
        ``0`` when every selected entry is loaded or present, ``1`` when an
        entry failed (re-run to resume), ``2`` when the load could not start.
    """
    args = _parse_args(argv)

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        summary = load_demo_corpus(
            db,
            manifest_path=args.manifest.resolve(),
            workspace_selector=args.workspace,
            timezone_name=args.timezone,
            dry_run=args.dry_run,
            limit=args.limit,
            progress_every=args.progress_every,
            replace=args.replace,
            retire_user_content=args.retire_user_content,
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
    for warning in summary.warnings:
        print(f"  warning: {warning}", file=sys.stderr)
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
