"""Load a generated synthetic corpus into one FermPlot workspace.

This is the *loading* half of the synthetic-data toolchain and the only half
that ships in the production image: generation and simulation stay under
``backend/scripts``, which ``backend/.dockerignore`` excludes. The operator
entrypoint is :mod:`app.db.load_demo_corpus`; ``scripts.synth_data.load_corpus``
re-exports these names so local dev tooling and the existing tests keep working.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.db.bulk import insert_models_in_batches
from app.db.corpus.fingerprint import (
    entry_fingerprint as _entry_fingerprint,
    manifest_fingerprint_payload as _manifest_fingerprint_payload,
    sha256_json as _sha256_json,
)
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.corpus.timestamps import (
    apply_measurement_timestamps,
    measurement_span_hours,
)
from app.db.corpus.workspace_lock import workspace_corpus_lock
from app.models.domain import (
    AssayResult,
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.metric_resolver import MetricResolver
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.upload_storage import (
    build_durable_upload_path,
    resolve_upload_path,
    resolve_upload_storage_dir,
)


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


@dataclass(frozen=True)
class CorpusTimeline:
    """Where one corpus load sits on the calendar.

    A corpus declares only relative time: each manifest entry carries a
    ``run_start_day`` offset, and its phases and events are hours from that
    run's own t=0. The timeline turns those offsets into absolute timestamps by
    pinning the corpus to an anchor — the ledger's creation time — so the
    generated company history reads as history that ends when it was loaded.
    Deriving the epoch from the ledger rather than the wall clock keeps a
    resumed load placing later entries exactly where the first pass placed the
    earlier ones.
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

    Every corpus run is loaded as ``completed``, so none of them may end in the
    future; the epoch therefore steps back from the anchor by both the spread of
    the corpus's ``run_start_day`` offsets and the longest run in it.
    """
    span_days = max((entry.get("run_start_day") or 0) for entry in entries)
    longest_run_h = max(_entry_span_hours(entry) for entry in entries)
    return CorpusTimeline(epoch=anchor - timedelta(days=span_days, hours=longest_run_h))


class MetricCatalogNotReadyError(RuntimeError):
    """Raised when the global metric catalog cannot resolve a corpus metric.

    Separate from the loader's other runtime failures because it has one fix an
    operator can act on — seed the catalog — and because production does not
    seed it as a side effect of anything else.
    """

    def __init__(self, unresolved: set[str]):
        self.unresolved = frozenset(unresolved)
        super().__init__(
            "global metric catalog is not ready for corpus measurements: "
            + ", ".join(sorted(unresolved))
        )


FaultHook = Callable[[str, str], None]
# Called after each manifest entry with (completed_entries, selected_entries,
# summary) so a long load can report progress without the loader choosing a
# reporting format.
ProgressHook = Callable[[int, int, "CorpusLoadSummary"], None]


def read_manifest(path: Path) -> list[dict[str, Any]]:
    """Read, validate, and return every manifest entry as a plain dict.

    Args:
        path: Path to a corpus ``manifest.jsonl``.

    Returns:
        One validated entry per line, in file order.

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
            # Validate on read so corpus/loader drift fails loudly here rather
            # than as a downstream KeyError; dump back to a dict so the
            # validated shape is exactly what the loader consumes.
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
    actual_fingerprint = _sha256_json(canonical_payload)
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
        metric_names.update(_assay_metrics(json.loads(truth_path.read_text())))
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
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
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
    """Validate and resumably load one canonical corpus.

    Args:
        db: An open session. This function commits it, once per entry.
        manifest_path: Path to the corpus ``manifest.jsonl``; artifact paths in
            the manifest are resolved relative to its directory.
        workspace: The target workspace; it must be persisted and active.
        actor: Operator or automation label recorded on generated records.
        timezone_name: IANA zone stored on the runs and their events.
        dry_run: Validate the manifest, the artifacts, and the metric catalog,
            then return without writing anything.
        limit: Load only the first N entries; the ledger stays resumable.
        fault_hook: Test seam invoked at named points inside each entry.
        progress_hook: Called after each entry with the number of entries
            processed, the number selected, and the running summary.
        storage_root: Upload storage root; defaults to the configured one.

    Returns:
        A summary of what was created, adopted, skipped, and failed.

    Raises:
        ValueError: If the actor label is blank, the limit is negative, the
            manifest is invalid, or the workspace is not persisted and active.
        MetricCatalogNotReadyError: If the global metric catalog cannot resolve
            a metric the corpus measures.
        RuntimeError: If an existing ledger disagrees with the manifest.
    """
    if not actor.strip():
        raise ValueError("actor label must not be empty")
    entries = read_manifest(manifest_path)
    workspace = _validate_target_workspace(db, workspace)
    base_dir = manifest_path.parent
    metric_names = _validate_artifacts(base_dir, entries)
    _validate_metric_readiness(db, metric_names)
    first = entries[0]
    summary = CorpusLoadSummary(
        corpus_name=first["corpus_name"],
        corpus_fingerprint=first["corpus_fingerprint"],
        generator_revision=first["generator_revision"],
        expected=first["expected_run_count"],
        expected_measurements=_expected_measurement_total(entries),
    )
    if limit is not None and limit < 0:
        raise ValueError("limit must be non-negative")
    if dry_run:
        return summary
    resolved_storage_root = (storage_root or resolve_upload_storage_dir()).resolve()

    with workspace_corpus_lock(db, workspace.id):
        _remove_orphaned_retained_sources(
            db,
            workspace.id,
            storage_root=resolved_storage_root,
        )
        ledger = _initialize_load_ledger(
            db,
            workspace=workspace,
            actor=actor,
            entries=entries,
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


def _expected_measurement_total(entries: list[dict[str, Any]]) -> int | None:
    counts = [entry.get("expected_measurement_count") for entry in entries]
    if any(count is None for count in counts):
        return None
    return sum(counts)


def _initialize_load_ledger(
    db: Session,
    *,
    workspace: Workspace,
    actor: str,
    entries: list[dict[str, Any]],
) -> CorpusLoad:
    first = entries[0]
    ledger = (
        db.query(CorpusLoad)
        .filter(
            CorpusLoad.workspace_id == workspace.id,
            CorpusLoad.corpus_name == first["corpus_name"],
        )
        .with_for_update()
        .one_or_none()
    )
    if ledger is None:
        ledger = CorpusLoad(
            workspace_id=workspace.id,
            corpus_name=first["corpus_name"],
            corpus_fingerprint=first["corpus_fingerprint"],
            manifest_schema_version=first["manifest_schema_version"],
            generator_revision=first["generator_revision"],
            expected_run_count=first["expected_run_count"],
            expected_measurement_count=_expected_measurement_total(entries),
            actor_label=actor,
            status="running",
        )
        db.add(ledger)
        db.flush()
        db.add_all(
            [
                CorpusLoadItem(
                    workspace_id=workspace.id,
                    corpus_load_id=ledger.id,
                    corpus_run_key=entry["corpus_run_key"],
                    entry_fingerprint=entry["entry_fingerprint"],
                    csv_sha256=entry["csv_sha256"],
                    truth_sha256=entry.get("truth_sha256"),
                )
                for entry in entries
            ]
        )
    elif ledger.corpus_fingerprint != first["corpus_fingerprint"]:
        raise RuntimeError(
            f"corpus {first['corpus_name']!r} already exists with a different fingerprint"
        )
    elif ledger.expected_run_count != first["expected_run_count"]:
        raise RuntimeError("existing corpus ledger has a different expected run count")
    elif ledger.expected_measurement_count != _expected_measurement_total(entries):
        raise RuntimeError("existing corpus ledger has a different measurement inventory")
    ledger.actor_label = actor
    ledger.status = "running"
    db.commit()
    return ledger


def _load_or_resume_entry(
    db: Session,
    *,
    ledger_id,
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
            _validate_adopted_run(db, completed_run, entry)
            _reconcile_retained_artifacts(
                db,
                completed_run,
                base_dir,
                entry,
                storage_root=storage_root,
            )
            db.commit()
            summary.skipped += 1
            return
        except Exception as exc:
            db.rollback()
            _record_failed_item(db, ledger_id, key, exc)
            summary.failed += 1
            summary.errors.append(f"{key}: {exc}")
            return
    if fault_hook is not None:
        fault_hook("before_entry", key)
    try:
        item.status = "running"
        item.attempt_count = (item.attempt_count or 0) + 1
        item.started_at = datetime.now(timezone.utc)
        item.error_message = None
        existing_run = _find_corpus_run(db, workspace.id, key)
        if existing_run is None:
            run, _, _ = _load_entry(
                db,
                base_dir,
                entry,
                timezone_name,
                actor,
                workspace,
                run_start=timeline.run_start(entry),
                storage_root=storage_root,
            )
            disposition = "created"
        else:
            _validate_adopted_run(db, existing_run, entry)
            _reconcile_retained_artifacts(
                db,
                existing_run,
                base_dir,
                entry,
                storage_root=storage_root,
            )
            run = existing_run
            disposition = "adopted"
        item.run_id = run.id
        item.status = "completed"
        item.disposition = disposition
        item.completed_at = datetime.now(timezone.utc)
        if fault_hook is not None:
            fault_hook("before_entry_commit", key)
        if disposition == "created":
            bump_run_data_revisions(
                db,
                workspace_id=workspace.id,
                run_ids=[run.id],
            )
        db.commit()
        if disposition == "created":
            summary.created += 1
        else:
            summary.adopted += 1
    except Exception as exc:
        db.rollback()
        _remove_orphaned_retained_sources(
            db,
            workspace.id,
            storage_root=storage_root,
        )
        _record_failed_item(db, ledger_id, key, exc)
        summary.failed += 1
        summary.errors.append(f"{key}: {exc}")
        return
    if fault_hook is not None:
        fault_hook("after_entry_commit", key)


def _record_failed_item(db: Session, ledger_id, key: str, exc: Exception) -> None:
    failed_item = (
        db.query(CorpusLoadItem)
        .filter(
            CorpusLoadItem.corpus_load_id == ledger_id,
            CorpusLoadItem.corpus_run_key == key,
        )
        .one()
    )
    failed_item.attempt_count = (failed_item.attempt_count or 0) + 1
    failed_item.started_at = datetime.now(timezone.utc)
    failed_item.status = "failed"
    failed_item.error_message = str(exc)[:2000]
    db.commit()


def _find_corpus_run(db: Session, workspace_id, corpus_run_key: str) -> Run | None:
    return (
        db.query(Run)
        .filter(
            Run.workspace_id == workspace_id,
            Run.run_metadata["corpus_run_key"].astext == corpus_run_key,
        )
        .one_or_none()
    )


def _validate_adopted_run(db: Session, run: Run, entry: dict[str, Any]) -> None:
    metadata = run.run_metadata or {}
    if metadata.get("csv_sha256") != entry["csv_sha256"]:
        raise RuntimeError(f"changed CSV checksum under corpus key {entry['corpus_run_key']}")
    if metadata.get("truth_sha256") != entry.get("truth_sha256"):
        raise RuntimeError(f"changed truth checksum under corpus key {entry['corpus_run_key']}")
    source = db.query(DataSource).filter(DataSource.run_id == run.id).one_or_none()
    if source is None or source.checksum != entry["csv_sha256"]:
        raise RuntimeError(
            f"run/source checksum conflict under corpus key {entry['corpus_run_key']}"
        )


def _finalize_load_ledger(db: Session, ledger_id, *, expected: int) -> None:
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
        ledger.completed_at = datetime.now(timezone.utc)
    elif failed:
        ledger.status = "failed"
    else:
        ledger.status = "running"
    db.commit()


def _load_entry(
    db: Session,
    base_dir: Path,
    entry: dict[str, Any],
    timezone_name: str,
    actor: str,
    workspace: Workspace,
    *,
    run_start: datetime,
    storage_root: Path | None = None,
) -> tuple[Run, DataSource, UploadedFile]:
    csv_path = _resolve_manifest_artifact(base_dir, entry["csv_path"])
    truth_path_value = entry.get("truth_path")
    truth_path = (
        _resolve_manifest_artifact(base_dir, truth_path_value)
        if truth_path_value is not None
        else None
    )
    checksum = entry["csv_sha256"]
    retained_root = (storage_root or resolve_upload_storage_dir()).resolve()
    source_id = uuid4()
    retained_dir = resolve_upload_path(str(source_id), storage_root=retained_root)
    retained_dir_preexisted = retained_dir.exists()

    run = Run(
        id=uuid4(),
        workspace_id=workspace.id,
        name=entry["run_name"],
        description=f"Synthetic {entry['organism']} process for {entry['product']}",
        status="completed",
        timezone=timezone_name,
        run_start_ts_utc=run_start,
        run_metadata=_run_metadata(entry),
    )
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
        id=source_id,
        workspace_id=workspace.id,
        run_id=run.id,
        uploaded_file_id=uploaded.id,
        source_type="csv_upload",
        source_name=entry["run_name"],
        checksum=checksum,
        ingested_at=datetime.now(timezone.utc),
        source_metadata={"synthetic": True, "manifest": entry},
    )
    # Materialize the two independent parents together, then their child. The
    # composite workspace foreign keys are intentionally not represented as ORM
    # relationships, so an explicit boundary preserves their database ordering.
    db.add_all([run, uploaded])
    db.flush()
    db.add(source)
    db.flush()

    try:
        retained_dir.mkdir(parents=True, exist_ok=True)
        _write_retained_source_identity(
            source.id,
            workspace.id,
            storage_root=retained_root,
        )
        retained_csv = _copy_retained_artifact(
            csv_path,
            source.id,
            storage_root=retained_root,
        )
        retained_truth = (
            _copy_retained_artifact(
                truth_path,
                source.id,
                storage_root=retained_root,
            )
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
        _apply_run_timestamps(db, run, run_start, timezone_name)
        _create_events_and_phases(db, run, entry, timezone_name, run_start, actor)
        if retained_truth is not None:
            _create_samples_and_assays(
                db,
                run,
                source,
                retained_csv,
                retained_truth,
                actor,
            )
        return run, source, uploaded
    except Exception:
        if not retained_dir_preexisted:
            shutil.rmtree(retained_dir, ignore_errors=True)
        raise


def _copy_retained_artifact(
    source_path: Path,
    data_source_id,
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


def _reconcile_retained_artifacts(
    db: Session,
    run: Run,
    base_dir: Path,
    entry: dict[str, Any],
    *,
    storage_root: Path,
) -> None:
    source = db.query(DataSource).filter(DataSource.run_id == run.id).one()
    uploaded = db.get(UploadedFile, source.uploaded_file_id)
    if uploaded is None:
        raise RuntimeError(f"adopted run {run.id} has no uploaded file")
    csv_path = _resolve_manifest_artifact(base_dir, entry["csv_path"])
    retained_csv = _copy_retained_artifact(
        csv_path,
        source.id,
        storage_root=storage_root,
    )
    _write_retained_source_identity(
        source.id,
        run.workspace_id,
        storage_root=storage_root,
    )
    uploaded.file_path = f"{source.id}/{retained_csv.name}"
    uploaded.file_size = retained_csv.stat().st_size
    truth_path_value = entry.get("truth_path")
    upload_metadata = dict(uploaded.upload_metadata or {})
    if truth_path_value is not None:
        truth_path = _resolve_manifest_artifact(base_dir, truth_path_value)
        retained_truth = _copy_retained_artifact(
            truth_path,
            source.id,
            storage_root=storage_root,
        )
        upload_metadata["synthetic_truth_path"] = f"{source.id}/{retained_truth.name}"
    uploaded.upload_metadata = upload_metadata


def _write_retained_source_identity(
    data_source_id,
    workspace_id,
    *,
    storage_root: Path,
) -> None:
    """Leave enough identity to reconcile files after a database-first reset."""
    directory = resolve_upload_path(str(data_source_id), storage_root=storage_root)
    identity_path = directory / ".fermplot-source.json"
    temporary = identity_path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(
            {
                "data_source_id": str(data_source_id),
                "workspace_id": str(workspace_id),
            },
            sort_keys=True,
        )
        + "\n"
    )
    temporary.replace(identity_path)


def _remove_orphaned_retained_sources(
    db: Session,
    workspace_id,
    *,
    storage_root: Path,
) -> None:
    """Remove identity-marked source directories with no committed DB row."""
    if not storage_root.is_dir():
        return
    for directory in storage_root.iterdir():
        if not directory.is_dir():
            continue
        identity_path = directory / ".fermplot-source.json"
        try:
            identity = json.loads(identity_path.read_text())
            identity_workspace_id = UUID(identity["workspace_id"])
            data_source_id = UUID(identity["data_source_id"])
        except (
            FileNotFoundError,
            KeyError,
            OSError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ):
            continue
        if identity_workspace_id != workspace_id:
            continue
        if directory.name != str(data_source_id):
            continue
        data_source = db.get(DataSource, data_source_id)
        if data_source is None:
            shutil.rmtree(directory)
        elif data_source.workspace_id != workspace_id:
            continue


def _run_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "synthetic": True,
        "manifest_schema_version": entry.get("manifest_schema_version"),
        "corpus_name": entry.get("corpus_name"),
        "corpus_run_key": entry.get("corpus_run_key"),
        "corpus_fingerprint": entry.get("corpus_fingerprint"),
        "entry_fingerprint": entry.get("entry_fingerprint"),
        "expected_run_count": entry.get("expected_run_count"),
        "csv_sha256": entry.get("csv_sha256"),
        "truth_sha256": entry.get("truth_sha256"),
        "campaign": entry.get("campaign"),
        "generator_revision": entry.get("generator_revision"),
        "program": entry.get("program"),
        "site": entry.get("site"),
        "scale_l": entry.get("scale_l"),
        "organism": entry.get("organism"),
        "product": entry.get("product"),
        "model_key": entry.get("model_key"),
        "operation_mode": entry.get("operation_mode"),
        "anomaly_profile": entry.get("anomaly_profile"),
        "seed": entry.get("seed"),
        "tags": entry.get("tags", []),
        "expected_demo_tags": entry.get("expected_demo_tags", []),
    }


def _apply_run_timestamps(
    db: Session,
    run: Run,
    run_start: datetime,
    timezone_name: str,
) -> None:
    """Give one freshly ingested corpus run the absolute clock its CSV lacks.

    Corpus CSVs hold relative hours only, so the ingestion pipeline leaves
    ``ts_utc`` NULL and falls back to the upload time for the run's boundaries.
    Projecting the corpus anchor over the measurements makes the run's absolute
    axis real, which is what Compare's absolute alignment and event anchoring
    read, and restates the boundaries from that same anchor.
    """
    apply_measurement_timestamps(
        db,
        run_id=run.id,
        run_start=run_start,
        timezone_name=timezone_name,
    )
    span_hours = measurement_span_hours(db, run_id=run.id)
    run.run_start_ts_utc = run_start
    if span_hours is not None:
        run.run_end_ts_utc = run_start + timedelta(hours=float(span_hours))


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
                end_ts_utc=run_start + timedelta(hours=float(end_h))
                if end_h is not None
                else None,
                description=f"Synthetic {phase['phase_type']} phase",
                phase_metadata={"synthetic": True},
            )
        )
    insert_models_in_batches(db, events)
    insert_models_in_batches(db, phases)


def _create_samples_and_assays(
    db: Session,
    run: Run,
    source: DataSource,
    csv_path: Path,
    truth_path: Path,
    actor: str,
) -> None:
    truth = json.loads(truth_path.read_text())
    assay_metrics = _assay_metrics(truth)
    if not assay_metrics:
        return
    parsed = CSVProcessor(db=db, require_db=False).parse_to_raw(str(csv_path))
    if not parsed.get("success"):
        # The pipeline already parsed and ingested this CSV; a failure here means
        # the run would commit with measurements but no assays. Abort the load.
        raise RuntimeError(f"assay parse failed for {csv_path.name}: {parsed.get('error')}")
    resolver = MetricResolver(db)
    metric_by_column = {
        column_name: resolver.resolve(column_name).metric
        for column_name in sorted(assay_metrics)
    }
    sample_by_time: dict[float, Sample] = {}
    assay_results: list[AssayResult] = []
    for record in parsed["raw_records"]:
        if record["column_name"] not in assay_metrics:
            continue
        time_h = float(record["time_hours"])
        sample = sample_by_time.get(time_h)
        if sample is None:
            sample = Sample(
                id=uuid4(),
                run_id=run.id,
                data_source_id=source.id,
                sample_code=f"{run.name}-T{time_h:.2f}",
                sample_name=f"{run.name} {time_h:.2f} h",
                sample_time_hours=time_h,
                time_source="synthetic",
                source_type="csv_upload",
                sample_metadata={"synthetic": True, "created_by": actor},
            )
            sample_by_time[time_h] = sample
        metric = metric_by_column[record["column_name"]]
        if metric is None:
            # Unresolved here means the corpus and seeded metric catalog drifted.
            print(f"warning: unresolved assay metric {record['column_name']!r} for run {run.name}")
            continue
        assay_results.append(
            AssayResult(
                id=uuid4(),
                sample_id=sample.id,
                run_id=run.id,
                data_source_id=source.id,
                measurement_type_id=metric.id,
                value_numeric=record["value_numeric"],
                method="synthetic_csv",
                quality="good",
                result_metadata={"synthetic": True, "column_name": record["column_name"]},
            )
        )
    insert_models_in_batches(db, list(sample_by_time.values()))
    insert_models_in_batches(db, assay_results)


def _assay_metrics(truth: dict[str, Any]) -> set[str]:
    for group in truth.get("series_groups", []):
        if group.get("name") == "assay":
            return set(group.get("metrics", []))
    return set()
