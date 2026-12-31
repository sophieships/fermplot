"""Immutable gzipped columnar-channel snapshots captured before generation superseding."""

from __future__ import annotations

import gzip
import io
import json
import math
import os
import tempfile
from collections.abc import Buffer, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.orm import Session, SessionTransaction

from app.core.digests import UTF8_COMPACT, Sha256Stream, canonical_bytes
from app.models.domain import DataSource, IngestionJob, MeasurementChannel, SourceProfileRevision
from app.services.retained_storage import fsync_directory
from app.services.upload_storage import resolve_upload_storage_dir

SUPERSEDED_SNAPSHOT_FORMAT = "channel_jsonl_gz_v1"
SUPERSEDED_GENERATIONS_DIR = "superseded_generations"
_STREAM_CHUNK_BYTES = 64 * 1024
_CHANNEL_YIELD_BATCH = 1
_PENDING_SNAPSHOTS_KEY = "_superseded_snapshot_pending_files"
_LISTENERS_INSTALLED_KEY = "_superseded_snapshot_listeners_installed"


class SupersededSnapshotError(Exception):
    """Base error for missing or corrupted superseded generation snapshots."""


class SupersededSnapshotMissingError(SupersededSnapshotError):
    """Raised when a recorded superseded snapshot file is absent on disk."""


class SupersededSnapshotChecksumMismatch(SupersededSnapshotError):
    """Raised when a superseded snapshot fails path, size, or SHA-256 verification."""


@dataclass(frozen=True, slots=True)
class SupersededSnapshotMetadata:
    """Recorded metadata for one immutable superseded generation snapshot."""

    job_id: UUID
    storage_key: str
    sha256: str
    byte_size: int
    row_count: int
    channel_count: int
    format: str
    parser_version: str | None
    source_profile_revision: int | None


class _HashingFileWriter(io.RawIOBase):
    """Forward compressed bytes to a binary file while tracking SHA-256 and byte length."""

    def __init__(self, target: BinaryIO) -> None:
        self._target = target
        self._digest = Sha256Stream()
        self.byte_size = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Buffer) -> int:
        with memoryview(data) as view:
            self._digest.update(view)
            self.byte_size += view.nbytes
            return self._target.write(view)

    def flush(self) -> None:
        if not self._target.closed:
            self._target.flush()

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def superseded_snapshot_storage_key(workspace_id: UUID, job_id: UUID) -> str:
    """Return the relative storage key under ``UPLOAD_STORAGE_DIR`` for a superseded job."""
    return f"{SUPERSEDED_GENERATIONS_DIR}/{workspace_id}/{job_id}.jsonl.gz"


def resolve_superseded_snapshot_path(
    storage_key: str,
    *,
    storage_root: Path | None = None,
    expected_workspace_id: UUID | None = None,
    expected_job_id: UUID | None = None,
) -> Path:
    """Resolve a snapshot storage key strictly inside ``UPLOAD_STORAGE_DIR/superseded_generations``.

    Raises:
        ValueError: If ``storage_key`` is empty, absolute, contains unsafe separators,
            diverges from the expected workspace/job canonical key, or resolves outside
            ``superseded_generations/``.
    """
    if not storage_key or "\\" in storage_key or "\x00" in storage_key:
        raise ValueError(f"invalid superseded snapshot storage key: {storage_key!r}")
    if expected_workspace_id is not None and expected_job_id is not None:
        canonical = superseded_snapshot_storage_key(expected_workspace_id, expected_job_id)
        if storage_key != canonical:
            raise ValueError(
                f"superseded snapshot key does not match workspace/job: {storage_key!r}"
            )
    key_path = Path(storage_key)
    if key_path.is_absolute() or ".." in key_path.parts:
        raise ValueError(f"superseded snapshot path must be relative: {storage_key!r}")
    root = (storage_root or resolve_upload_storage_dir()).resolve()
    base = (root / SUPERSEDED_GENERATIONS_DIR).resolve()
    if expected_workspace_id is not None:
        base = (base / str(expected_workspace_id)).resolve()
    resolved = (root / key_path).resolve()
    if not resolved.is_relative_to(base) or resolved == base:
        raise ValueError(
            f"superseded snapshot path escapes superseded_generations root: {storage_key!r}"
        )
    return resolved


def serialize_channel_record(channel: MeasurementChannel) -> dict[str, Any]:
    """Serialize one ``MeasurementChannel`` row into a columnar JSON-safe dictionary."""
    return {
        "id": str(channel.id),
        "workspace_id": str(channel.workspace_id),
        "run_id": str(channel.run_id),
        "data_source_id": str(channel.data_source_id),
        "ingestion_job_id": str(channel.ingestion_job_id),
        "acquisition_id": str(channel.acquisition_id),
        "acquisition_source_segment_id": str(channel.acquisition_source_segment_id),
        "chunk_no": channel.chunk_no,
        "column_name": channel.column_name,
        "measurement_type_id": (
            str(channel.measurement_type_id) if channel.measurement_type_id is not None else None
        ),
        "measurement_type_version": channel.measurement_type_version,
        "variable_name": channel.variable_name,
        "variable_display_name": channel.variable_display_name,
        "unit_symbol": channel.unit_symbol,
        "unit_id": str(channel.unit_id) if channel.unit_id is not None else None,
        "source_unit_id": (
            str(channel.source_unit_id) if channel.source_unit_id is not None else None
        ),
        "unit_resolution": channel.unit_resolution,
        "unit_evidence": channel.unit_evidence,
        "unit_review": channel.unit_review,
        "metric_mapping_id": (
            str(channel.metric_mapping_id) if channel.metric_mapping_id is not None else None
        ),
        "time_source": channel.time_source,
        "timezone": channel.timezone,
        "time_hours": list(channel.time_hours),
        "value": [
            None if (item is None or not math.isfinite(item)) else item for item in channel.value
        ],
        "source_value": (list(channel.source_value) if channel.source_value is not None else None),
        "row_index": list(channel.row_index),
        "ts_utc": (
            [stamp.isoformat() if stamp is not None else None for stamp in channel.ts_utc]
            if channel.ts_utc is not None
            else None
        ),
        "quality": list(channel.quality) if channel.quality is not None else None,
        "value_condition": (
            list(channel.value_condition) if channel.value_condition is not None else None
        ),
        "flag_detail": channel.flag_detail,
        "point_count": channel.point_count,
        "first_time_hours": channel.first_time_hours,
        "last_time_hours": channel.last_time_hours,
        "min_value": channel.min_value,
        "max_value": channel.max_value,
        "last_value": channel.last_value,
        "created_at": channel.created_at.isoformat(),
    }


def _is_same_or_descendant(
    tx: SessionTransaction | None,
    rolled_back: SessionTransaction,
) -> bool:
    current = tx
    while current is not None:
        if current is rolled_back:
            return True
        current = current.parent
    return False


def _file_identity(path: Path) -> tuple[int, int]:
    stat = os.stat(path)
    return (stat.st_dev, stat.st_ino)


def _unlink_if_same_file(path: Path, expected_identity: tuple[int, int]) -> None:
    try:
        current = _file_identity(path)
    except FileNotFoundError:
        return
    if current == expected_identity:
        path.unlink(missing_ok=True)


def _ensure_rollback_listeners(
    db: Session,
) -> list[tuple[SessionTransaction | None, Path, tuple[int, int]]]:
    pending: list[tuple[SessionTransaction | None, Path, tuple[int, int]]] = db.info.setdefault(
        _PENDING_SNAPSHOTS_KEY, []
    )
    if db.info.get(_LISTENERS_INSTALLED_KEY):
        return pending

    def _on_soft_rollback(
        session: Session,
        previous_transaction: SessionTransaction,
    ) -> None:
        tracked: list[tuple[SessionTransaction | None, Path, tuple[int, int]]] = session.info.get(
            _PENDING_SNAPSHOTS_KEY, []
        )
        kept: list[tuple[SessionTransaction | None, Path, tuple[int, int]]] = []
        for entry_tx, path, identity in tracked:
            if entry_tx is None or _is_same_or_descendant(entry_tx, previous_transaction):
                _unlink_if_same_file(path, identity)
            else:
                kept.append((entry_tx, path, identity))
        tracked[:] = kept

    def _on_commit(session: Session) -> None:
        # SQLAlchemy fires after_commit for nested savepoints too; only clear when the
        # outermost transaction commits so an outer rollback still cleans up files.
        if session.get_nested_transaction() is not None:
            return
        tracked: list[tuple[SessionTransaction | None, Path, tuple[int, int]]] = session.info.get(
            _PENDING_SNAPSHOTS_KEY, []
        )
        tracked.clear()

    def _on_transaction_end(
        session: Session,
        transaction: SessionTransaction,
    ) -> None:
        # Clean up any pending snapshot files if an outer transaction ends without
        # having committed (e.g. implicit session closure or deferred commit error).
        if transaction.parent is not None:
            return
        tracked: list[tuple[SessionTransaction | None, Path, tuple[int, int]]] = session.info.get(
            _PENDING_SNAPSHOTS_KEY, []
        )
        for _entry_tx, path, identity in tracked:
            _unlink_if_same_file(path, identity)
        tracked.clear()

    event.listen(db, "after_soft_rollback", _on_soft_rollback)
    event.listen(db, "after_commit", _on_commit)
    event.listen(db, "after_transaction_end", _on_transaction_end)
    db.info[_LISTENERS_INSTALLED_KEY] = True
    return pending


def _register_rollback_cleanup(
    db: Session,
    path: Path,
    identity: tuple[int, int] | None = None,
) -> None:
    pending = _ensure_rollback_listeners(db)
    current_tx = db.get_nested_transaction() or db.get_transaction()
    pending.append((current_tx, path, _file_identity(path) if identity is None else identity))


def write_channel_snapshot_file(
    *,
    workspace_id: UUID,
    job_id: UUID,
    channels: Iterable[MeasurementChannel],
    parser_version: str | None = None,
    source_profile_revision: int | None = None,
    storage_root: Path | None = None,
) -> tuple[SupersededSnapshotMetadata, Path]:
    """Stream channel rows to an atomic deterministic ``.jsonl.gz`` file without DB writes.

    Writes one canonical UTF-8 JSON line per ``MeasurementChannel`` row into a temporary
    file in the destination directory, computes SHA-256 while streaming through
    ``gzip.GzipFile(..., mtime=0)``, calls ``os.fsync``, and atomically replaces the
    destination path.
    """
    storage_key = superseded_snapshot_storage_key(workspace_id, job_id)
    target_path = resolve_superseded_snapshot_path(storage_key, storage_root=storage_root)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    fd, raw_tmp = tempfile.mkstemp(
        prefix=f".{job_id}.",
        suffix=".jsonl.gz.tmp",
        dir=target_path.parent,
    )
    tmp_path = Path(raw_tmp)
    row_count = 0
    channel_count = 0
    try:
        with os.fdopen(fd, "wb") as raw_file:
            hashing = _HashingFileWriter(raw_file)
            with gzip.GzipFile(filename="", mode="wb", fileobj=hashing, mtime=0) as gz:
                for channel in channels:
                    line = canonical_bytes(serialize_channel_record(channel), UTF8_COMPACT) + b"\n"
                    gz.write(line)
                    row_count += channel.point_count
                    channel_count += 1
            hashing.close()
            raw_file.flush()
            os.fsync(raw_file.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        fsync_directory(target_path.parent)
    except BaseException:
        target_path.unlink(missing_ok=True)
        raise

    metadata = SupersededSnapshotMetadata(
        job_id=job_id,
        storage_key=storage_key,
        sha256=hashing.hexdigest(),
        byte_size=hashing.byte_size,
        row_count=row_count,
        channel_count=channel_count,
        format=SUPERSEDED_SNAPSHOT_FORMAT,
        parser_version=parser_version,
        source_profile_revision=source_profile_revision,
    )
    return metadata, target_path


def _resolve_profile_revision_number(
    db: Session,
    prior_job: IngestionJob,
    data_source: DataSource,
) -> int | None:
    revision_id: UUID | None = None
    details = prior_job.step_details if isinstance(prior_job.step_details, dict) else {}
    published = details.get("published_profile_revision_id")
    if isinstance(published, str):
        try:
            revision_id = UUID(published)
        except ValueError:
            revision_id = None
    if revision_id is None:
        revision_id = data_source.source_profile_revision_id
    if revision_id is None:
        return None
    revision = db.get(SourceProfileRevision, revision_id)
    return revision.revision_number if revision is not None else None


def capture_superseded_generation_snapshots(
    db: Session,
    *,
    data_source: DataSource,
    replacing_job_id: UUID,
    storage_root: Path | None = None,
) -> list[SupersededSnapshotMetadata]:
    """Persist immutable snapshots for superseded generations before their channels are deleted."""
    prior_job_ids = list(
        db.scalars(
            select(MeasurementChannel.ingestion_job_id)
            .where(
                MeasurementChannel.data_source_id == data_source.id,
                MeasurementChannel.ingestion_job_id != replacing_job_id,
            )
            .distinct()
            .order_by(MeasurementChannel.ingestion_job_id)
        ).all()
    )
    if not prior_job_ids:
        return []

    captured: list[SupersededSnapshotMetadata] = []
    for prior_job_id in prior_job_ids:
        prior_job = db.get(IngestionJob, prior_job_id)
        if prior_job is None:
            continue
        channels = db.scalars(
            select(MeasurementChannel)
            .where(
                MeasurementChannel.data_source_id == data_source.id,
                MeasurementChannel.ingestion_job_id == prior_job_id,
            )
            .order_by(
                MeasurementChannel.acquisition_source_segment_id,
                MeasurementChannel.chunk_no,
                MeasurementChannel.id,
            )
            .execution_options(yield_per=_CHANNEL_YIELD_BATCH)
        )
        metadata, target_path = write_channel_snapshot_file(
            workspace_id=data_source.workspace_id,
            job_id=prior_job_id,
            channels=channels,
            parser_version=data_source.parser_version,
            source_profile_revision=_resolve_profile_revision_number(db, prior_job, data_source),
            storage_root=storage_root,
        )
        _register_rollback_cleanup(db, target_path, _file_identity(target_path))
        prior_job.superseded_snapshot_storage_key = metadata.storage_key
        prior_job.superseded_snapshot_sha256 = metadata.sha256
        prior_job.superseded_snapshot_bytes = metadata.byte_size
        prior_job.superseded_snapshot_row_count = metadata.row_count
        prior_job.superseded_snapshot_format = metadata.format
        prior_job.superseded_snapshot_parser_version = metadata.parser_version
        prior_job.superseded_snapshot_source_profile_revision = metadata.source_profile_revision
        captured.append(metadata)

    db.flush()
    return captured


def verify_superseded_snapshot_file(
    storage_key: str,
    *,
    expected_sha256: str,
    expected_bytes: int | None = None,
    expected_workspace_id: UUID | None = None,
    expected_job_id: UUID | None = None,
    storage_root: Path | None = None,
) -> Path:
    """Resolve and verify a superseded snapshot file's existence, byte length, and SHA-256.

    Raises:
        SupersededSnapshotMissingError: The snapshot file is missing on disk.
        SupersededSnapshotChecksumMismatch: The path is unsafe or bytes/SHA-256 disagree.
    """
    try:
        path = resolve_superseded_snapshot_path(
            storage_key,
            storage_root=storage_root,
            expected_workspace_id=expected_workspace_id,
            expected_job_id=expected_job_id,
        )
    except ValueError as exc:
        raise SupersededSnapshotChecksumMismatch(str(exc)) from exc
    if not path.is_file():
        raise SupersededSnapshotMissingError(f"Superseded snapshot missing: {storage_key}")
    digest = Sha256Stream()
    total = 0
    with path.open("rb") as stored:
        while chunk := stored.read(_STREAM_CHUNK_BYTES):
            digest.update(chunk)
            total += len(chunk)
    if expected_bytes is not None and total != expected_bytes:
        raise SupersededSnapshotChecksumMismatch(
            f"Superseded snapshot size mismatch for {storage_key}: "
            f"expected {expected_bytes}, got {total}"
        )
    if digest.hexdigest() != expected_sha256:
        raise SupersededSnapshotChecksumMismatch(
            f"Superseded snapshot SHA-256 mismatch for {storage_key}"
        )
    return path


def iter_verified_superseded_snapshot_bytes(
    storage_key: str,
    *,
    expected_sha256: str,
    expected_bytes: int | None = None,
    expected_workspace_id: UUID | None = None,
    expected_job_id: UUID | None = None,
    storage_root: Path | None = None,
    chunk_size: int = _STREAM_CHUNK_BYTES,
) -> Iterator[bytes]:
    """Stream raw ``.jsonl.gz`` snapshot bytes while verifying length and SHA-256."""
    try:
        path = resolve_superseded_snapshot_path(
            storage_key,
            storage_root=storage_root,
            expected_workspace_id=expected_workspace_id,
            expected_job_id=expected_job_id,
        )
    except ValueError as exc:
        raise SupersededSnapshotChecksumMismatch(str(exc)) from exc
    if not path.is_file():
        raise SupersededSnapshotMissingError(f"Superseded snapshot missing: {storage_key}")
    digest = Sha256Stream()
    total = 0
    with path.open("rb") as stored:
        while chunk := stored.read(chunk_size):
            digest.update(chunk)
            total += len(chunk)
            yield chunk
    if expected_bytes is not None and total != expected_bytes:
        raise SupersededSnapshotChecksumMismatch(
            f"Superseded snapshot size mismatch for {storage_key}: "
            f"expected {expected_bytes}, got {total}"
        )
    if digest.hexdigest() != expected_sha256:
        raise SupersededSnapshotChecksumMismatch(
            f"Superseded snapshot SHA-256 mismatch for {storage_key}"
        )


def read_superseded_snapshot_records(
    storage_key: str,
    *,
    expected_sha256: str,
    expected_bytes: int | None = None,
    storage_root: Path | None = None,
) -> Iterator[dict[str, Any]]:
    """Verify a superseded snapshot's SHA-256 and stream parsed channel JSONL records."""
    path = verify_superseded_snapshot_file(
        storage_key,
        expected_sha256=expected_sha256,
        expected_bytes=expected_bytes,
        storage_root=storage_root,
    )
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            stripped = line.strip()
            if stripped:
                yield json.loads(stripped)
