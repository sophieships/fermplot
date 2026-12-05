"""Load a generated synthetic corpus into one FermPlot workspace.

The shipped loading half of the synthetic-data toolchain; generation stays under
``backend/scripts``. ``scripts.synth_data.load_corpus`` re-exports these names.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.csv_processor import CSVProcessor
from app.core.digests import (
    ASCII_COMPACT,
    ASCII_SPACED,
    canonical_bytes,
    canonical_digest,
    sha256_hex,
)
from app.core.run_status import RunStatus
from app.db.bulk import insert_models_in_batches
from app.db.corpus.assays import (
    CorpusAssayUpload,
    assay_artifact_name,
    assay_csv_to_restore,
    assay_metrics,
    derive_assay_csv,
    ingest_assay_upload,
    write_retained_bytes,
)
from app.db.corpus.entry_run import build_corpus_run, validate_adopted_run
from app.db.corpus.fingerprint import (
    entry_fingerprint as _entry_fingerprint,
)
from app.db.corpus.fingerprint import (
    manifest_fingerprint_payload as _manifest_fingerprint_payload,
)
from app.db.corpus.load_ledger import (
    PreviewRefreshBlocked,
    expected_measurement_total,
    prepare_load_ledger,
)
from app.db.corpus.manifest import SITE_TIMEZONES, SyntheticRunManifest
from app.db.corpus.organisms import validate_corpus_organisms
from app.db.corpus.preview_purge import require_development_preview
from app.db.corpus.workspace_lock import workspace_corpus_lock
from app.models.domain import (
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    ProcessPhase,
    Run,
    RunEvent,
    UploadedFile,
    Workspace,
)
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.metric_resolver import MetricResolver
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    assert_retained_paths_unpinned,
    finish_retained_upload,
    reserve_retained_upload,
    retained_file_exclusion,
)
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_status_moves import publish_run_status
from app.services.run_temporal_boundaries import declare_run_origin
from app.services.upload_storage import (
    build_durable_upload_path,
    resolve_upload_path,
    resolve_upload_storage_dir,
)

logger = logging.getLogger(__name__)

__all__ = [
    "SOURCE_IDENTITY_MARKER",
    "CorpusLoadSummary",
    "CorpusTimeline",
    "FaultHook",
    "MetricCatalogNotReadyError",
    "PreviewRefreshBlocked",
    "ProgressHook",
    "corpus_timeline",
    "load_corpus",
    "read_manifest",
    "refresh_development_preview",
]


@dataclass
class CorpusLoadSummary:
    """Operator-facing result for one resumable load invocation."""

    corpus_name: str
    corpus_fingerprint: str
    generator_revision: str
    expected: int
    expected_measurements: int | None
    created: int = 0
    adopted: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    previous_fingerprint: str | None = None


@dataclass(frozen=True)
class CorpusTimeline:
    """Where one corpus load sits on the calendar: absolute t=0 per ``run_start_day`` offset.

    The epoch derives from the ledger's creation time, not the wall clock, so a
    resumed load places later entries where the first pass placed the earlier ones.
    """

    epoch: datetime

    def run_start(self, entry: dict[str, Any]) -> datetime:
        """Return the absolute t=0 of one manifest entry."""
        return self.epoch + timedelta(days=entry.get("run_start_day") or 0)


def _entry_span_hours(entry: dict[str, Any]) -> float:
    """Return how many hours of process one manifest entry describes."""
    ends = [float(phase["end_time_hours"]) for phase in entry.get("phases", [])]
    ends += [
        float(event["time_hours"])
        for event in entry.get("events", [])
        if event.get("time_hours") is not None
    ]
    return max(ends, default=0.0)


def corpus_timeline(entries: list[dict[str, Any]], anchor: datetime) -> CorpusTimeline:
    """Place a corpus so that its last run ends at ``anchor``.

    Every run loads as ``completed``, so none may end in the future.
    """
    span_days = max((entry.get("run_start_day") or 0) for entry in entries)
    longest_run_h = max(_entry_span_hours(entry) for entry in entries)
    return CorpusTimeline(epoch=anchor - timedelta(days=span_days, hours=longest_run_h))


class MetricCatalogNotReadyError(RuntimeError):
    """Raised when the global metric catalog cannot resolve a corpus metric; seed the catalog."""

    def __init__(self, unresolved: set[str]) -> None:
        self.unresolved = frozenset(unresolved)
        super().__init__(
            "global metric catalog is not ready for corpus measurements: "
            + ", ".join(sorted(unresolved))
        )


SOURCE_IDENTITY_MARKER = ".fermplot-source.json"
_ASSAYS_BEFORE_UPLOAD = (
    "{key}: loaded before assays were an assay upload; replace the corpus to reload them"
)
FaultHook = Callable[[str, str], None]
# Called after each manifest entry with (completed_entries, selected_entries, summary).
ProgressHook = Callable[[int, int, "CorpusLoadSummary"], None]


def read_manifest(path: Path) -> list[dict[str, Any]]:
    """Read, validate, and return every ``manifest.jsonl`` entry as a plain dict, in file order.

    Raises:
        ValueError: If the manifest is empty, its corpus-identity fields differ
            between lines, a run key repeats, or a declared fingerprint does
            not match the value recomputed from the entry.
    """
    entries: list[dict[str, Any]] = []
    with path.open() as handle:
        for line in handle:
            if not line.strip():
                continue
            entries.append(SyntheticRunManifest.model_validate_json(line).model_dump())
    _validate_manifest_identity(entries)
    return entries


def _validate_manifest_identity(entries: list[dict[str, Any]]) -> None:
    if not entries:
        raise ValueError("corpus manifest is empty")
    corpus_names = {entry["corpus_name"] for entry in entries}
    fingerprints = {entry["corpus_fingerprint"] for entry in entries}
    expected_counts = {entry["expected_run_count"] for entry in entries}
    schema_versions = {entry["manifest_schema_version"] for entry in entries}
    generator_revisions = {entry["generator_revision"] for entry in entries}
    if any(
        len(values) != 1
        for values in (
            corpus_names,
            fingerprints,
            expected_counts,
            schema_versions,
            generator_revisions,
        )
    ):
        raise ValueError("manifest-level corpus identity fields must be identical")
    expected_count = next(iter(expected_counts))
    if expected_count != len(entries):
        raise ValueError(f"manifest expected {expected_count} entries but contains {len(entries)}")
    run_keys = [entry["corpus_run_key"] for entry in entries]
    if len(set(run_keys)) != len(run_keys):
        raise ValueError("manifest corpus_run_key values must be unique")
    validated_entries = [
        SyntheticRunManifest.model_validate(entry)
        for entry in sorted(entries, key=lambda item: item["corpus_run_key"])
    ]
    for entry in validated_entries:
        calculated_entry_fingerprint = _entry_fingerprint(entry)
        if entry.entry_fingerprint != calculated_entry_fingerprint:
            raise ValueError(
                f"manifest entry fingerprint mismatch for {entry.corpus_run_key}: "
                f"declared {entry.entry_fingerprint}, "
                f"calculated {calculated_entry_fingerprint}"
            )
    canonical_payload = [_manifest_fingerprint_payload(entry) for entry in validated_entries]
    actual_fingerprint = canonical_digest(canonical_payload, ASCII_COMPACT)
    declared_fingerprint = next(iter(fingerprints))
    if actual_fingerprint != declared_fingerprint:
        raise ValueError(
            "manifest corpus fingerprint mismatch: "
            f"declared {declared_fingerprint}, calculated {actual_fingerprint}"
        )


def _validate_artifacts(base_dir: Path, entries: list[dict[str, Any]]) -> set[str]:
    metric_names: set[str] = set()
    for entry in entries:
        csv_path = _resolve_manifest_artifact(base_dir, entry["csv_path"])
        _require_checksum(csv_path, entry["csv_sha256"])
        parsed = CSVProcessor(require_db=False).parse_to_raw(str(csv_path))
        if not parsed.get("success"):
            raise ValueError(
                f"measurement inventory parse failed for "
                f"{entry['corpus_run_key']}: {parsed.get('error')}"
            )
        metric_names.update(record["column_name"] for record in parsed["raw_records"])
        expected_measurements = entry.get("expected_measurement_count")
        if expected_measurements is not None:
            actual_measurements = len(parsed["raw_records"])
            if actual_measurements != expected_measurements:
                raise ValueError(
                    f"measurement inventory mismatch for {entry['corpus_run_key']}: "
                    f"expected {expected_measurements}, got {actual_measurements}"
                )
        truth_path_value = entry.get("truth_path")
        truth_checksum = entry.get("truth_sha256")
        if truth_path_value is None:
            if truth_checksum is not None:
                raise ValueError(
                    f"{entry['corpus_run_key']} declares a truth checksum without a path"
                )
            continue
        truth_path = _resolve_manifest_artifact(base_dir, truth_path_value)
        if truth_checksum is None:
            raise ValueError(f"{entry['corpus_run_key']} truth artifact has no checksum")
        _require_checksum(truth_path, truth_checksum)
        metric_names.update(assay_metrics(json.loads(truth_path.read_text())))
    return metric_names


def _resolve_manifest_artifact(base_dir: Path, relative_path: str) -> Path:
    path = Path(relative_path)
    if path.is_absolute():
        raise ValueError(f"manifest artifact path must be relative: {relative_path}")
    resolved_base = base_dir.resolve()
    resolved = (resolved_base / path).resolve()
    if not resolved.is_relative_to(resolved_base):
        raise ValueError(f"manifest artifact escapes its corpus directory: {relative_path}")
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    return resolved


def _require_checksum(path: Path, expected: str) -> None:
    actual = sha256_hex(path.read_bytes())
    if actual != expected:
        raise ValueError(
            f"artifact checksum mismatch for {path.name}: expected {expected}, got {actual}"
        )


def _validate_metric_readiness(
    db: Session,
    metric_names: set[str],
) -> None:
    resolver = MetricResolver(db)
    unresolved = {
        metric_name for metric_name in metric_names if resolver.resolve(metric_name).metric is None
    }
    if unresolved:
        raise MetricCatalogNotReadyError(unresolved)


def load_corpus(
    db: Session,
    manifest_path: Path,
    *,
    workspace: Workspace,
    actor: str,
    timezone_name: str = "America/Los_Angeles",
    dry_run: bool = False,
    limit: int | None = None,
    fault_hook: FaultHook | None = None,
    progress_hook: ProgressHook | None = None,
    storage_root: Path | None = None,
) -> CorpusLoadSummary:
    """Validate and resumably load one canonical corpus, committing once per entry.

    Artifact paths in the manifest resolve relative to its directory.
    ``fault_hook`` is a test seam invoked at named points inside each entry.

    Returns:
        A summary of what was created, adopted, skipped, and failed.

    Raises:
        ValueError: If the actor label is blank, the limit is negative, the
            manifest is invalid, or the workspace is not persisted and active.
        MetricCatalogNotReadyError: If the global metric catalog cannot resolve
            a metric the corpus measures.
        CorpusOrganismError: If an entry's organism string is unknown, or its code
            has no active catalogue row.
        RuntimeError: If an existing ledger disagrees with the manifest.
    """
    return _load_corpus(
        db,
        manifest_path,
        workspace=workspace,
        actor=actor,
        timezone_name=timezone_name,
        dry_run=dry_run,
        limit=limit,
        fault_hook=fault_hook,
        progress_hook=progress_hook,
        storage_root=storage_root,
    )


def refresh_development_preview(
    db: Session,
    manifest_path: Path,
    *,
    workspace: Workspace,
    actor: str,
    timezone_name: str = "America/Los_Angeles",
    dry_run: bool = False,
    storage_root: Path | None = None,
) -> CorpusLoadSummary:
    """Ensure the preview in its seeded development workspace.

    Raises PreviewRefreshBlocked if existing dependencies require keeping the old load.
    A dry run validates the manifest and target without writing data.
    """
    return _load_corpus(
        db,
        manifest_path,
        workspace=workspace,
        actor=actor,
        timezone_name=timezone_name,
        dry_run=dry_run,
        storage_root=storage_root,
        development_preview=True,
    )


def _load_corpus(
    db: Session,
    manifest_path: Path,
    *,
    workspace: Workspace,
    actor: str,
    timezone_name: str,
    dry_run: bool,
    storage_root: Path | None,
    limit: int | None = None,
    fault_hook: FaultHook | None = None,
    progress_hook: ProgressHook | None = None,
    development_preview: bool = False,
) -> CorpusLoadSummary:
    if not actor.strip():
        raise ValueError("actor label must not be empty")
    entries = read_manifest(manifest_path)
    workspace = _validate_target_workspace(db, workspace)
    first = entries[0]
    if development_preview:
        require_development_preview(workspace, first["corpus_name"])
    base_dir = manifest_path.parent
    metric_names = _validate_artifacts(base_dir, entries)
    _validate_metric_readiness(db, metric_names)
    validate_corpus_organisms(db, entries)
    summary = CorpusLoadSummary(
        corpus_name=first["corpus_name"],
        corpus_fingerprint=first["corpus_fingerprint"],
        generator_revision=first["generator_revision"],
        expected=first["expected_run_count"],
        expected_measurements=expected_measurement_total(entries),
    )
    if limit is not None and limit < 0:
        raise ValueError("limit must be non-negative")
    if dry_run:
        return summary
    resolved_storage_root = (storage_root or resolve_upload_storage_dir()).resolve()

    with (
        retained_file_exclusion(resolved_storage_root),
        workspace_corpus_lock(db, workspace.id),
    ):
        if not development_preview:
            _remove_orphaned_retained_sources(
                db, workspace.id, storage_root=resolved_storage_root, warnings=summary.warnings
            )
        ledger = _initialize_load_ledger(
            db,
            workspace=workspace,
            actor=actor,
            entries=entries,
            summary=summary,
            development_preview=development_preview,
            storage_root=resolved_storage_root,
        )
        if ledger is None:
            summary.skipped = summary.expected
            return summary
        if development_preview:
            _remove_orphaned_retained_sources(
                db, workspace.id, storage_root=resolved_storage_root, warnings=summary.warnings
            )
        timeline = corpus_timeline(entries, ledger.created_at)
        selected_entries = entries if limit is None else entries[:limit]
        for processed, entry in enumerate(selected_entries, start=1):
            _load_or_resume_entry(
                db,
                ledger_id=ledger.id,
                timeline=timeline,
                workspace=workspace,
                actor=actor,
                timezone_name=timezone_name,
                base_dir=base_dir,
                entry=entry,
                summary=summary,
                fault_hook=fault_hook,
                storage_root=resolved_storage_root,
            )
            if progress_hook is not None:
                progress_hook(processed, len(selected_entries), summary)
        _finalize_load_ledger(db, ledger.id, expected=len(entries))
        return summary


def _validate_target_workspace(db: Session, workspace: Workspace) -> Workspace:
    with db.no_autoflush:
        persisted = db.scalar(select(Workspace).where(Workspace.id == workspace.id))
    if persisted is None:
        raise ValueError(f"target workspace {workspace.id} is not persisted")
    if persisted.status != "active":
        raise ValueError(
            f"target workspace {persisted.slug!r} is not active (status={persisted.status!r})"
        )
    return persisted


def _initialize_load_ledger(
    db: Session,
    *,
    workspace: Workspace,
    actor: str,
    entries: list[dict[str, Any]],
    summary: CorpusLoadSummary,
    development_preview: bool,
    storage_root: Path,
) -> CorpusLoad | None:
    ledger, summary.previous_fingerprint = prepare_load_ledger(
        db,
        workspace=workspace,
        actor=actor,
        entries=entries,
        expected_measurements=summary.expected_measurements,
        warnings=summary.warnings,
        development_preview=development_preview,
        storage_root=storage_root,
    )
    if ledger is not None:
        db.commit()
    return ledger


def _load_or_resume_entry(
    db: Session,
    *,
    ledger_id: UUID,
    timeline: CorpusTimeline,
    workspace: Workspace,
    actor: str,
    timezone_name: str,
    base_dir: Path,
    entry: dict[str, Any],
    summary: CorpusLoadSummary,
    fault_hook: FaultHook | None,
    storage_root: Path,
) -> None:
    key = entry["corpus_run_key"]
    item = (
        db.query(CorpusLoadItem)
        .filter(CorpusLoadItem.corpus_load_id == ledger_id, CorpusLoadItem.corpus_run_key == key)
        .with_for_update()
        .one()
    )
    if (
        item.entry_fingerprint != entry["entry_fingerprint"]
        or item.csv_sha256 != entry["csv_sha256"]
        or item.truth_sha256 != entry.get("truth_sha256")
    ):
        raise RuntimeError(f"ledger identity conflicts with manifest entry {key}")
    completed_run = (
        db.get(Run, item.run_id) if item.status == "completed" and item.run_id is not None else None
    )
    if item.status == "completed" and item.run_id is not None and completed_run is not None:
        try:
            assay_source = _adopted_assay_source(db, completed_run, base_dir, entry, summary)
            write = _adopt_retained_source(
                db,
                completed_run,
                base_dir,
                entry,
                assay_source=assay_source,
                storage_root=storage_root,
            )
        except Exception as exc:  # noqa: BLE001 - one bad entry is recorded and the load continues
            db.rollback()
            _record_failed_item(db, ledger_id, key, exc)
            summary.failed += 1
            summary.errors.append(f"{key}: {exc}")
            return
        summary.skipped += 1
        _settle_source_write(db, write, storage_root=storage_root, summary=summary, key=key)
        return
    if fault_hook is not None:
        fault_hook("before_entry", key)
    write: _SourceWrite | None = None
    try:
        _restart_item(item, "running", None)
        csv_path, truth_path = _entry_artifacts(base_dir, entry)
        existing_run = _find_corpus_run(db, workspace.id, key)
        if existing_run is None:
            assay_upload = derive_assay_csv(db, entry, csv_path, truth_path)
            write = _planned_source_write(
                uuid4(),
                workspace.id,
                csv_path,
                truth_path,
                assay_csv=assay_upload.content if assay_upload is not None else None,
                storage_root=storage_root,
            )
            with retained_file_exclusion(storage_root, (write.directory,)):
                if write.directory.exists():
                    raise RuntimeError(
                        f"retained source directory {write.directory.name} already exists"
                    )
                try:
                    _reserve_source_write(db, write, workspace.id, storage_root=storage_root)
                    run, _, _ = _load_entry(
                        db,
                        csv_path,
                        truth_path,
                        entry,
                        SITE_TIMEZONES.get(entry["site"], timezone_name),
                        actor,
                        workspace,
                        run_start=timeline.run_start(entry),
                        assay_upload=assay_upload,
                        write=write,
                        storage_root=storage_root,
                    )
                    _complete_item(item, run, "created")
                    if fault_hook is not None:
                        fault_hook("before_entry_commit", key)
                    bump_run_data_revisions(db, workspace_id=workspace.id, run_ids=[run.id])
                except Exception:
                    db.rollback()
                    shutil.rmtree(write.directory, ignore_errors=True)
                    raise
                _commit_created_entry(db, item=item, run=run, write=write, summary=summary, key=key)
            summary.created += 1
        else:
            assay_source = _adopted_assay_source(db, existing_run, base_dir, entry, summary)
            write = _adopt_retained_source(
                db,
                existing_run,
                base_dir,
                entry,
                assay_source=assay_source,
                storage_root=storage_root,
                before_commit=lambda: _complete_item(item, existing_run, "adopted"),
            )
            summary.adopted += 1
    except Exception as exc:  # noqa: BLE001 - one bad entry is recorded and the load continues
        db.rollback()
        if write is not None:
            _release_failed_write(db, write, storage_root=storage_root, summary=summary, key=key)
        _record_failed_item(db, ledger_id, key, exc)
        _remove_orphaned_retained_sources(
            db,
            workspace.id,
            storage_root=storage_root,
            warnings=summary.warnings,
        )
        summary.failed += 1
        summary.errors.append(f"{key}: {exc}")
        return
    _settle_source_write(db, write, storage_root=storage_root, summary=summary, key=key)
    if fault_hook is not None:
        fault_hook("after_entry_commit", key)


def _commit_created_entry(
    db: Session,
    *,
    item: CorpusLoadItem,
    run: Run,
    write: _SourceWrite,
    summary: CorpusLoadSummary,
    key: str,
) -> None:
    """Commit the entry; a lost acknowledgement is settled by re-reading the ledger.

    Only bytes the ledger proves unpublished are removed. When the ledger cannot be
    re-read the bytes and their charge stay for reconciliation and the error propagates.
    """
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        db.refresh(item)
        if item.status != "completed" or item.run_id != run.id:
            shutil.rmtree(write.directory, ignore_errors=True)
            raise
        summary.warnings.append(
            f"{key}: commit acknowledgement lost; the ledger shows the entry published: {exc}"
        )


def _complete_item(item: CorpusLoadItem, run: Run, disposition: str) -> None:
    item.run_id = run.id
    item.status = "completed"
    item.disposition = disposition
    item.completed_at = utc_now()


def _entry_artifacts(base_dir: Path, entry: dict[str, Any]) -> tuple[Path, Path | None]:
    csv_path = _resolve_manifest_artifact(base_dir, entry["csv_path"])
    truth_path_value = entry.get("truth_path")
    truth_path = (
        _resolve_manifest_artifact(base_dir, truth_path_value)
        if truth_path_value is not None
        else None
    )
    return csv_path, truth_path


@dataclass
class _SourceWrite:
    """The retained artifacts one entry writes into a source directory under one admission."""

    source_id: UUID
    directory: Path
    paths: tuple[Path, ...]
    max_bytes: int
    reservation_id: UUID | None = None


def _source_identity(data_source_id: UUID, workspace_id: UUID) -> bytes:
    return (
        canonical_bytes(
            {"data_source_id": str(data_source_id), "workspace_id": str(workspace_id)},
            ASCII_SPACED,
        )
        + b"\n"
    )


def _planned_source_write(
    source_id: UUID,
    workspace_id: UUID,
    csv_path: Path,
    truth_path: Path | None,
    *,
    assay_csv: bytes | None,
    storage_root: Path,
) -> _SourceWrite:
    directory = resolve_upload_path(str(source_id), storage_root=storage_root)
    artifacts = [csv_path] if truth_path is None else [csv_path, truth_path]
    names = [artifact.name for artifact in artifacts]
    max_bytes = sum(artifact.stat().st_size for artifact in artifacts)
    if assay_csv is not None:
        names.append(assay_artifact_name(csv_path))
        max_bytes += len(assay_csv)
    paths = [
        build_durable_upload_path(str(source_id), name, storage_root=storage_root, create=False)
        for name in names
    ]
    identity = _source_identity(source_id, workspace_id)
    return _SourceWrite(
        source_id=source_id,
        directory=directory,
        paths=(*paths, directory / SOURCE_IDENTITY_MARKER),
        max_bytes=max_bytes + len(identity),
    )


def _reserve_source_write(
    db: Session, write: _SourceWrite, workspace_id: UUID, *, storage_root: Path
) -> None:
    write.reservation_id = reserve_retained_upload(
        db.get_bind(),
        workspace_id=workspace_id,
        request_id=write.source_id,
        attempt_id=uuid4(),
        max_bytes=write.max_bytes,
        storage_root=storage_root,
    )


def _settle_source_write(
    db: Session,
    write: _SourceWrite | None,
    *,
    storage_root: Path,
    summary: CorpusLoadSummary,
    key: str,
) -> None:
    """Release the admission of committed bytes; a bookkeeping failure is only a warning."""
    if write is None:
        return
    try:
        finish_retained_upload(
            db.get_bind(),
            write.reservation_id,
            retained_paths=write.paths,
            storage_root=storage_root,
        )
    except Exception as exc:  # noqa: BLE001 - accounting runs after the commit and must not fail it
        logger.warning(
            "Committed corpus reservation %s requires reconciliation",
            write.reservation_id,
            exc_info=True,
        )
        summary.warnings.append(f"{key}: retained byte accounting needs reconciliation: {exc}")


def _release_failed_write(
    db: Session,
    write: _SourceWrite,
    *,
    storage_root: Path,
    summary: CorpusLoadSummary,
    key: str,
) -> None:
    cleaned_paths = None if write.directory.exists() else write.paths
    try:
        abandon_retained_upload(
            db.get_bind(),
            write.reservation_id,
            cleaned_paths=cleaned_paths,
            storage_root=storage_root,
        )
    except Exception as exc:  # noqa: BLE001 - accounting runs after the commit and must not fail it
        logger.warning(
            "Unpublished corpus reservation %s requires reconciliation",
            write.reservation_id,
            exc_info=True,
        )
        summary.warnings.append(f"{key}: retained byte reservation kept for reconciliation: {exc}")


def _record_failed_item(db: Session, ledger_id: UUID, key: str, exc: Exception) -> None:
    failed_item = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.corpus_run_key == key,
        )
        .one()
    )
    _restart_item(failed_item, "failed", str(exc)[:2000])
    db.commit()


def _restart_item(item: CorpusLoadItem, status: str, error_message: str | None) -> None:
    item.status = status
    item.attempt_count = (item.attempt_count or 0) + 1
    item.started_at = utc_now()
    item.error_message = error_message
    item.disposition = None
    item.run_id = None
    item.completed_at = None


def _find_corpus_run(db: Session, workspace_id: UUID, corpus_run_key: str) -> Run | None:
    return (
        db.query(Run)
        .filter(
            Run.workspace_id == workspace_id,
            Run.run_metadata["corpus_run_key"].astext == corpus_run_key,
        )
        .one_or_none()
    )


def _adopted_assay_source(
    db: Session,
    run: Run,
    base_dir: Path,
    entry: dict[str, Any],
    summary: CorpusLoadSummary,
) -> DataSource | None:
    """Validate an adopted run and return the assay source it was loaded with.

    The stored source is trusted rather than derived again, so a later catalogue or parser
    change does not refuse a loaded run. A run without one is warned about when its entry
    has assays: it was loaded before they were an upload of their own.
    """
    assay_source = validate_adopted_run(db, run, entry)
    if assay_source is None and derive_assay_csv(db, entry, *_entry_artifacts(base_dir, entry)):
        summary.warnings.append(_ASSAYS_BEFORE_UPLOAD.format(key=entry["corpus_run_key"]))
    return assay_source


def _finalize_load_ledger(db: Session, ledger_id: UUID, *, expected: int) -> None:
    ledger = db.get(CorpusLoad, ledger_id)
    assert ledger is not None
    completed = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.status == "completed",
        )
        .count()
    )
    failed = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.status == "failed",
        )
        .count()
    )
    ledger.failed_count = failed
    ledger.created_count = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.status == "completed",
            CorpusLoadItem.disposition == "created",
        )
        .count()
    )
    ledger.adopted_count = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.status == "completed",
            CorpusLoadItem.disposition == "adopted",
        )
        .count()
    )
    if completed == expected:
        ledger.status = "completed"
        ledger.completed_at = utc_now()
    elif failed:
        ledger.status = "failed"
    else:
        ledger.status = "limited"
    db.commit()


def _load_entry(
    db: Session,
    csv_path: Path,
    truth_path: Path | None,
    entry: dict[str, Any],
    timezone_name: str,
    actor: str,
    workspace: Workspace,
    *,
    run_start: datetime,
    assay_upload: CorpusAssayUpload | None,
    write: _SourceWrite,
    storage_root: Path,
) -> tuple[Run, DataSource, UploadedFile]:
    """Write one entry's source, rows and assays; the caller holds the source exclusion."""
    run = build_corpus_run(entry, timezone_name, workspace)
    uploaded = UploadedFile(
        id=uuid4(),
        workspace_id=workspace.id,
        filename=csv_path.name,
        file_path=None,
        file_size=csv_path.stat().st_size,
        status="processing",
        upload_metadata={
            "synthetic_truth_path": None,
            "generated_csv_path": str(csv_path),
            "generated_truth_path": str(truth_path) if truth_path is not None else None,
            "manifest": entry,
        },
    )
    source = DataSource(
        id=write.source_id,
        workspace_id=workspace.id,
        run_id=run.id,
        uploaded_file_id=uploaded.id,
        source_type="csv_upload",
        source_name=entry["run_name"],
        interpretation_timezone=timezone_name,
        interpretation_options=(
            canonical_bytes(
                {"excluded_columns": sorted(assay_upload.columns)}, ASCII_COMPACT
            ).decode()
            if assay_upload is not None
            else None
        ),
        checksum=entry["csv_sha256"],
        ingested_at=utc_now(),
        source_metadata={"synthetic": True, "manifest": entry},
    )
    # The composite workspace foreign keys are not ORM relationships, so the
    # parents must be flushed before their child.
    db.add_all([run, uploaded])
    db.flush()
    db.add(source)
    db.flush()
    declare_run_origin(db, run, run_start)

    write.directory.mkdir(parents=True)
    _write_retained_source_identity(source.id, workspace.id, storage_root=storage_root)
    retained_csv = _copy_retained_artifact(csv_path, source.id, storage_root=storage_root)
    retained_truth = (
        _copy_retained_artifact(truth_path, source.id, storage_root=storage_root)
        if truth_path is not None
        else None
    )
    uploaded.file_path = f"{source.id}/{retained_csv.name}"
    uploaded.file_size = retained_csv.stat().st_size
    upload_metadata = dict(uploaded.upload_metadata or {})
    upload_metadata["synthetic_truth_path"] = (
        f"{source.id}/{retained_truth.name}" if retained_truth is not None else None
    )
    uploaded.upload_metadata = upload_metadata

    job = IngestionPipeline(db).run(
        file_path=str(retained_csv),
        data_source_id=str(source.id),
        run_id=str(run.id),
        timezone=timezone_name,
        actor=actor,
        workspace_id=workspace.id,
    )
    uploaded.status = "completed" if job.status == "completed" else "failed"
    if job.status != "completed":
        raise RuntimeError(f"ingestion failed for {entry['corpus_run_key']}")
    _create_events_and_phases(db, run, entry, timezone_name, run_start, actor)
    if assay_upload is not None:
        ingest_assay_upload(
            db,
            run,
            entry,
            assay_upload.content,
            csv_path=csv_path,
            timezone_name=timezone_name,
            actor=actor,
            workspace=workspace,
            retained_source_id=write.source_id,
            storage_root=storage_root,
        )
    db.flush()
    if not publish_run_status(
        db,
        run,
        AuditContext(actor_name=actor, source="system"),
        source=RunStatus.DRAFT,
        target=RunStatus.COMPLETED,
    ):
        raise RuntimeError(f"corpus run {entry['corpus_run_key']} has no curated generation")
    return run, source, uploaded


def _copy_retained_artifact(
    source_path: Path,
    data_source_id: UUID,
    *,
    storage_root: Path,
) -> Path:
    destination = build_durable_upload_path(
        str(data_source_id),
        source_path.name,
        storage_root=storage_root,
    )
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    shutil.copy2(source_path, temporary)
    temporary.replace(destination)
    return destination


def _adopt_retained_source(
    db: Session,
    run: Run,
    base_dir: Path,
    entry: dict[str, Any],
    *,
    assay_source: DataSource | None,
    storage_root: Path,
    before_commit: Callable[[], None] = lambda: None,
) -> _SourceWrite | None:
    """Bring an adopted run's retained artifacts up to the manifest and commit.

    Artifacts whose retained bytes already match are left on their inode. Differing bytes
    are refused while a manifest pins them and otherwise replaced under a byte admission;
    that admission is returned unreleased, and stays charged if the commit fails.
    """
    source = (
        db.query(DataSource)
        .filter(DataSource.run_id == run.id, DataSource.source_kind == "timeseries")
        .one()
    )
    uploaded = db.get(UploadedFile, source.uploaded_file_id)
    if uploaded is None:
        raise RuntimeError(f"adopted run {run.id} has no uploaded file")
    csv_path, truth_path = _entry_artifacts(base_dir, entry)
    directory = resolve_upload_path(str(source.id), storage_root=storage_root)
    with retained_file_exclusion(storage_root, (directory,)):
        db.refresh(source)
        db.refresh(uploaded)
        assay_csv = assay_csv_to_restore(
            db, entry, csv_path, truth_path, source.id, assay_source, storage_root=storage_root
        )
        write = _changed_artifacts(
            source.id,
            run.workspace_id,
            csv_path,
            truth_path,
            entry,
            assay_csv=assay_csv,
            storage_root=storage_root,
        )
        if write is not None:
            assert_retained_paths_unpinned(db, storage_root=storage_root, paths=write.paths)
            _reserve_source_write(db, write, run.workspace_id, storage_root=storage_root)
            directory.mkdir(parents=True, exist_ok=True)
            for artifact in (csv_path, truth_path):
                if artifact is not None and directory / artifact.name in write.paths:
                    _copy_retained_artifact(artifact, source.id, storage_root=storage_root)
            assay_path = directory / assay_artifact_name(csv_path)
            if assay_csv is not None and assay_path in write.paths:
                write_retained_bytes(assay_path, assay_csv)
            if directory / SOURCE_IDENTITY_MARKER in write.paths:
                _write_retained_source_identity(
                    source.id, run.workspace_id, storage_root=storage_root
                )
        uploaded.file_path = f"{source.id}/{csv_path.name}"
        uploaded.file_size = csv_path.stat().st_size
        upload_metadata = dict(uploaded.upload_metadata or {})
        if truth_path is not None:
            upload_metadata["synthetic_truth_path"] = f"{source.id}/{truth_path.name}"
        uploaded.upload_metadata = upload_metadata
        before_commit()
        db.commit()
    return write


def _changed_artifacts(
    source_id: UUID,
    workspace_id: UUID,
    csv_path: Path,
    truth_path: Path | None,
    entry: dict[str, Any],
    *,
    assay_csv: bytes | None,
    storage_root: Path,
) -> _SourceWrite | None:
    """Plan the retained artifacts whose bytes differ from the manifest; None when none do."""
    directory = resolve_upload_path(str(source_id), storage_root=storage_root)
    identity = _source_identity(source_id, workspace_id)
    expected = [(csv_path.name, entry["csv_sha256"], csv_path.stat().st_size)]
    if truth_path is not None:
        expected.append((truth_path.name, entry["truth_sha256"], truth_path.stat().st_size))
    if assay_csv is not None:
        expected.append((assay_artifact_name(csv_path), sha256_hex(assay_csv), len(assay_csv)))
    changed: list[tuple[Path, int]] = []
    for name, digest, size in expected:
        retained = build_durable_upload_path(
            str(source_id), name, storage_root=storage_root, create=False
        )
        if not (retained.is_file() and sha256_hex(retained.read_bytes()) == digest):
            changed.append((retained, size))
    marker = directory / SOURCE_IDENTITY_MARKER
    if not (marker.is_file() and marker.read_bytes() == identity):
        changed.append((marker, len(identity)))
    if not changed:
        return None
    return _SourceWrite(
        source_id=source_id,
        directory=directory,
        paths=tuple(path for path, _ in changed),
        max_bytes=sum(size for _, size in changed),
    )


def _write_retained_source_identity(
    data_source_id: UUID,
    workspace_id: UUID,
    *,
    storage_root: Path,
) -> None:
    """Leave enough identity to reconcile files after a database-first reset."""
    directory = resolve_upload_path(str(data_source_id), storage_root=storage_root)
    identity_path = directory / SOURCE_IDENTITY_MARKER
    temporary = identity_path.with_suffix(".tmp")
    temporary.write_bytes(_source_identity(data_source_id, workspace_id))
    temporary.replace(identity_path)


def _marked_orphan_source(directory: Path, workspace_id: UUID, warnings: list[str]) -> UUID | None:
    """The data source a marker names, when it belongs to this workspace and directory."""
    raw = None
    try:
        raw = (directory / SOURCE_IDENTITY_MARKER).read_text()
        identity = json.loads(raw)
        identity_workspace_id = UUID(identity["workspace_id"])
        if identity_workspace_id != workspace_id:
            return None
        data_source_id = UUID(identity["data_source_id"])
    except FileNotFoundError:
        return None
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        content = f" {raw[:200]!r}" if raw is not None else ""
        message = f"{directory}: rejected source marker{content}: {exc}"
        if message not in warnings:
            warnings.append(message)
        return None
    if directory.name != str(data_source_id):
        return None
    return data_source_id


def _remove_orphaned_retained_sources(
    db: Session,
    workspace_id: UUID,
    *,
    storage_root: Path,
    warnings: list[str],
) -> None:
    """Remove identity-marked source directories with no committed DB row.

    A directory another writer holds, or one a manifest pins, is left in place.
    """
    if not storage_root.is_dir():
        return
    for directory in storage_root.iterdir():
        if (
            not directory.is_dir()
            or _marked_orphan_source(directory, workspace_id, warnings) is None
        ):
            continue
        try:
            with retained_file_exclusion(storage_root, (directory,)):
                data_source_id = _marked_orphan_source(directory, workspace_id, warnings)
                if data_source_id is None or db.get(DataSource, data_source_id) is not None:
                    continue
                if (
                    db.scalar(
                        select(UploadedFile.id)
                        .where(
                            UploadedFile.file_path.startswith(f"{data_source_id}/", autoescape=True)
                        )
                        .limit(1)
                    )
                    is not None
                ):
                    continue
                assert_retained_paths_unpinned(db, storage_root=storage_root, paths=(directory,))
                shutil.rmtree(directory)
        except RetainedStorageError as exc:
            if exc.code not in {"retained_storage_busy", "retained_evidence_pinned"}:
                raise


def _create_events_and_phases(
    db: Session,
    run: Run,
    entry: dict[str, Any],
    timezone_name: str,
    run_start: datetime,
    actor: str,
) -> None:
    events = []
    for event in entry.get("events", []):
        time_h = event.get("time_hours")
        events.append(
            RunEvent(
                id=uuid4(),
                run_id=run.id,
                event_type=event["event_type"],
                event_ts_utc=run_start + timedelta(hours=float(time_h))
                if time_h is not None
                else None,
                time_source="synthetic",
                timezone=timezone_name,
                description=event.get("description"),
                event_metadata={"synthetic": True},
                created_by=actor,
            )
        )

    phases = []
    for phase in entry.get("phases", []):
        start_h = phase.get("start_time_hours")
        end_h = phase.get("end_time_hours")
        phases.append(
            ProcessPhase(
                id=uuid4(),
                run_id=run.id,
                phase_type=phase["phase_type"],
                start_time_hours=start_h,
                end_time_hours=end_h,
                start_ts_utc=run_start + timedelta(hours=float(start_h))
                if start_h is not None
                else None,
                end_ts_utc=run_start + timedelta(hours=float(end_h)) if end_h is not None else None,
                description=f"Synthetic {phase['phase_type']} phase",
                phase_metadata={"synthetic": True},
            )
        )
    insert_models_in_batches(db, events)
    insert_models_in_batches(db, phases)
