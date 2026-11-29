"""Build one coherent bundle of a database snapshot and every retained file it references.

The caller holds whole-volume exclusion and an open read-only REPEATABLE READ transaction
whose snapshot is exported to ``pg_dump``. The snapshot's scope is admitted against explicit
bounds before anything is materialised, files are enumerated from it, copied in bounded
blocks with digests verified and the inventory streamed, and the bundle is published by one
atomic rename only after every directory is durable and the dump succeeded. Unknown charges
are recorded verbatim; a backup certifies nothing as garbage (docs/ops/retained-backup.md).
"""

from __future__ import annotations

import json
import os
import platform
import stat
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Session

from app.core.clock import utc_now
from app.core.digests import ASCII_COMPACT, Sha256Stream, canonical_bytes
from app.db.client_dsn import client_dbname
from app.models.domain import (
    DataSource,
    MeasurementType,
    RetainedStorageCapacity,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    StagedSourceFile,
    Unit,
    UploadedFile,
)
from app.services.retained_input_files import COPY_BYTES, retained_relative_key
from app.services.retained_storage import _safe_path, fsync_directory
from app.services.scientific_catalog import read_catalog_epoch, scientific_catalog_fingerprint
from app.services.scientific_methods import IMPLEMENTATION_DIGEST
from app.services.scientific_readiness import readiness_digest

BUNDLE_SCHEMA_VERSION = 1
PAGE_SIZE = 1000
MAX_BUNDLE_FILES = 100_000
MAX_BUDGET_ROWS = 1000
MAX_CATALOGUE_ROWS = 20_000
MAX_CATALOGUE_BYTES = 64 * 1024 * 1024
DUMP_NAME = "database.dump"
FILES_NAME = "files.jsonl"
MANIFEST_NAME = "backup.json"
SOURCE_MARKER = ".fermplot-source.json"

Checkpoint = Callable[[], None]


class RetainedBackupError(RuntimeError):
    """The bundle cannot be completed as a faithful copy of the snapshot's file closure."""


@dataclass(frozen=True, slots=True)
class RequiredFile:
    """One file the database snapshot references, with the digest it claims when it has one."""

    key: str
    role: str
    expected_sha256: str | None
    expected_bytes: int | None
    required: bool


@dataclass(frozen=True, slots=True)
class CopiedFile:
    """One file copied into the bundle and the digest measured while copying."""

    key: str
    role: str
    sha256: str
    bytes: int
    expected_sha256: str | None


def _count(db: Session, model: type[DeclarativeBase]) -> int:
    return db.execute(select(func.count()).select_from(model)).scalar_one()


def admit_bundle_scope(db: Session) -> dict:
    """Admit the snapshot against the bundle's explicit bounds before anything is materialised.

    Raises:
        RetainedBackupError: The file, budget or catalogue population exceeds a bound.
    """
    counts = {
        "blobs": _count(db, ScientificBlob),
        "source_pins": _count(db, ScientificManifestSource),
        "uploads": _count(db, UploadedFile),
        "staged_files": _count(db, StagedSourceFile),
        "budgets": _count(db, ScientificStorageBudget),
        "catalogue_rows": _count(db, MeasurementType) + _count(db, Unit),
        "catalogue_bytes": db.execute(
            text(
                "SELECT pg_total_relation_size('measurement_types') "
                "+ pg_total_relation_size('units')"
            )
        ).scalar_one(),
    }
    # Every upload can contribute its original, its source marker and a truth file.
    projected_files = (
        counts["blobs"]
        + counts["source_pins"]
        + 3 * counts["uploads"]
        + counts["staged_files"]
    )
    if projected_files > MAX_BUNDLE_FILES:
        raise RetainedBackupError("retained_bundle_too_many_files")
    if counts["budgets"] > MAX_BUDGET_ROWS:
        raise RetainedBackupError("retained_bundle_too_many_budgets")
    if (
        counts["catalogue_rows"] > MAX_CATALOGUE_ROWS
        or counts["catalogue_bytes"] > MAX_CATALOGUE_BYTES
    ):
        raise RetainedBackupError("retained_bundle_catalogue_too_large")
    return counts | {"projected_files": projected_files}


def _claim(files: dict[str, RequiredFile], candidate: RequiredFile) -> None:
    existing = files.get(candidate.key)
    if existing is None:
        files[candidate.key] = candidate
        return
    for field in ("expected_sha256", "expected_bytes"):
        theirs, ours = getattr(existing, field), getattr(candidate, field)
        if theirs is not None and ours is not None and theirs != ours:
            raise RetainedBackupError(f"snapshot disagrees about {field} of {candidate.key}")
    files[candidate.key] = RequiredFile(
        key=candidate.key,
        role=existing.role,
        expected_sha256=existing.expected_sha256 or candidate.expected_sha256,
        expected_bytes=(
            candidate.expected_bytes if existing.expected_bytes is None else existing.expected_bytes
        ),
        required=existing.required or candidate.required,
    )


def enumerate_required_files(
    db: Session, *, storage_root: Path, checkpoint: Checkpoint
) -> dict[str, RequiredFile]:
    """Every file the admitted snapshot references, deduplicated by portable key.

    Blobs and manifest pins are required. Uploaded originals, staged source files, source
    markers and synthetic truth files that no manifest pins are enumerated too, but their
    absence is recorded rather than fatal. The result is bounded by ``admit_bundle_scope``.
    """
    files: dict[str, RequiredFile] = {}
    for blob in db.execute(
        select(ScientificBlob.storage_key, ScientificBlob.sha256, ScientificBlob.byte_length)
        .order_by(ScientificBlob.workspace_id, ScientificBlob.storage_key)
        .execution_options(yield_per=PAGE_SIZE)
    ):
        checkpoint()
        _claim(files, RequiredFile(blob[0], "chunk", blob[1], blob[2], True))
    for pin in db.execute(
        select(
            ScientificManifestSource.storage_key,
            ScientificManifestSource.sha256,
            ScientificManifestSource.byte_length,
            ScientificManifestSource.role,
        )
        .order_by(ScientificManifestSource.manifest_id, ScientificManifestSource.storage_key)
        .execution_options(yield_per=PAGE_SIZE)
    ):
        checkpoint()
        _claim(files, RequiredFile(pin[0], pin[3], pin[1], pin[2], True))
    for upload in db.execute(
        select(
            UploadedFile.file_path,
            UploadedFile.upload_metadata["synthetic_truth_path"].astext,
            UploadedFile.upload_metadata["manifest"]["truth_sha256"].astext,
            UploadedFile.file_size,
            DataSource.checksum,
        )
        .outerjoin(DataSource, DataSource.uploaded_file_id == UploadedFile.id)
        .where(UploadedFile.file_path.is_not(None))
        .order_by(UploadedFile.id)
        .execution_options(yield_per=PAGE_SIZE)
    ):
        checkpoint()
        file_path, truth_path, truth_digest, file_size, checksum = upload
        key = retained_relative_key(file_path, storage_root=storage_root)
        _claim(files, RequiredFile(key, "original_upload", checksum, file_size, False))
        marker = str(Path(key).parent / SOURCE_MARKER)
        _claim(files, RequiredFile(marker, "source_marker", None, None, False))
        if truth_path:
            truth_key = retained_relative_key(truth_path, storage_root=storage_root)
            _claim(files, RequiredFile(truth_key, "synthetic_truth", truth_digest, None, False))
    for staged in db.execute(
        select(StagedSourceFile.file_path, StagedSourceFile.sha256, StagedSourceFile.size_bytes)
        .order_by(StagedSourceFile.id)
        .execution_options(yield_per=PAGE_SIZE)
    ):
        checkpoint()
        _claim(files, RequiredFile(staged[0], "staged_source", staged[1], staged[2], False))
    if len(files) > MAX_BUNDLE_FILES:
        raise RetainedBackupError("retained_bundle_too_many_files")
    return files


def fsync_tree(root: Path, *, checkpoint: Checkpoint = lambda: None) -> int:
    """Fsync every directory under ``root`` including itself; returns how many."""
    count = 0
    for directory, _, _ in os.walk(root):
        checkpoint()
        fsync_directory(Path(directory))
        count += 1
    return count


def copy_verified(
    source: Path, destination: Path, expected: RequiredFile, *, checkpoint: Checkpoint
) -> CopiedFile:
    """Copy one regular file in bounded blocks, hashing as it goes, and fsync the result.

    Directory durability is the caller's: it fsyncs the whole tree before publishing.

    Raises:
        RetainedBackupError: The source is not a regular file, changed while it was read,
            or its digest or length differs from what the snapshot claims.
    """
    checkpoint()
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise RetainedBackupError(f"{expected.key} is not a regular file")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".copying-{destination.name}")
        digest = Sha256Stream()
        total = 0
        with open(temporary, "wb") as output:
            while True:
                checkpoint()
                block = os.read(descriptor, COPY_BYTES)
                if not block:
                    break
                digest.update(block)
                total += len(block)
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
        after = os.fstat(descriptor)
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            raise RetainedBackupError(f"{expected.key} changed while it was being copied")
    finally:
        os.close(descriptor)
    sha256 = digest.hexdigest()
    if expected.expected_sha256 is not None and sha256 != expected.expected_sha256:
        raise RetainedBackupError(f"{expected.key} digest differs from the snapshot's claim")
    if expected.expected_bytes is not None and total != expected.expected_bytes:
        raise RetainedBackupError(f"{expected.key} length differs from the snapshot's claim")
    os.rename(temporary, destination)
    return CopiedFile(expected.key, expected.role, sha256, total, expected.expected_sha256)


def copy_required_files(
    files: Iterable[RequiredFile],
    *,
    storage_root: Path,
    staging: Path,
    unavailable: list[str],
    checkpoint: Checkpoint,
) -> Iterator[CopiedFile]:
    """Copy each enumerated file under ``staging/files`` as it is yielded.

    Missing optional files are appended to ``unavailable``; a missing required file fails.
    """
    for expected in sorted(files, key=lambda item: item.key):
        checkpoint()
        source = _safe_path(storage_root / expected.key, storage_root)
        if not source.exists():
            if expected.required:
                raise RetainedBackupError(f"required retained file {expected.key} is missing")
            unavailable.append(expected.key)
            continue
        yield copy_verified(
            source, staging / "files" / expected.key, expected, checkpoint=checkpoint
        )


def write_file_inventory(
    copied: Iterable[CopiedFile], path: Path, *, checkpoint: Checkpoint
) -> tuple[str, int, int]:
    """Stream one JSON line per copied file; returns the inventory digest, count and bytes."""
    digest = Sha256Stream()
    count = 0
    total = 0
    with open(path, "w", encoding="utf-8") as output:
        for item in copied:
            checkpoint()
            line = (
                canonical_bytes(
                    {
                        "key": item.key,
                        "role": item.role,
                        "sha256": item.sha256,
                        "bytes": item.bytes,
                        "expected_sha256": item.expected_sha256,
                    },
                    ASCII_COMPACT,
                ).decode()
                + "\n"
            )
            output.write(line)
            digest.update(line.encode())
            count += 1
            total += item.bytes
        output.flush()
        os.fsync(output.fileno())
    return digest.hexdigest(), count, total


def file_sha256(path: Path, *, checkpoint: Checkpoint = lambda: None) -> tuple[str, int]:
    """Digest and length of one file, read in bounded blocks."""
    digest = Sha256Stream()
    total = 0
    with open(path, "rb") as handle:
        while block := handle.read(COPY_BYTES):
            checkpoint()
            digest.update(block)
            total += len(block)
    return digest.hexdigest(), total


def snapshot_context(db: Session) -> dict:
    """Schema, catalogue, accounting and graph identity of the admitted snapshot."""
    database, server_version, schema_revision = db.execute(
        text(
            "SELECT current_database(), current_setting('server_version_num')::integer, "
            "(SELECT version_num FROM alembic_version)"
        )
    ).one()
    capacity = db.get(RetainedStorageCapacity, 1)
    reservations = {
        state: {"count": count, "remaining_bytes": int(remaining)}
        for state, count, remaining in db.execute(
            select(
                ScientificStorageReservation.state,
                func.count(),
                func.coalesce(func.sum(ScientificStorageReservation.remaining_bytes), 0),
            ).group_by(ScientificStorageReservation.state)
        )
    }
    budgets = [
        {
            "workspace_id": str(row.workspace_id),
            "retained_limit_bytes": row.retained_limit_bytes,
            "accounted_bytes": row.accounted_bytes,
            "reserved_bytes": row.reserved_bytes,
            "measurement_digest": row.measurement_digest,
        }
        for row in db.execute(
            select(ScientificStorageBudget).order_by(ScientificStorageBudget.workspace_id)
        ).scalars()
    ]
    return {
        "database": database,
        "server_version_num": server_version,
        "schema_revision": schema_revision,
        "catalogue_epoch": read_catalog_epoch(db),
        "catalogue_fingerprint": scientific_catalog_fingerprint(db),
        "capacity": None
        if capacity is None
        else {
            "volume_device": capacity.volume_device,
            "minimum_free_bytes": capacity.minimum_free_bytes,
            "reserved_bytes": capacity.reserved_bytes,
            "measurement_digest": capacity.measurement_digest,
        },
        "budgets": budgets,
        "reservations": reservations,
        "remaining_bytes": sum(item["remaining_bytes"] for item in reservations.values()),
        "counts": {
            "blobs": _count(db, ScientificBlob),
            "manifests": _count(db, ScientificInputManifest),
            "chunks": _count(db, ScientificManifestChunk),
            "source_pins": _count(db, ScientificManifestSource),
            "uploads": _count(db, UploadedFile),
            "workspaces_with_budgets": len(budgets),
        },
    }


def build_identity() -> dict:
    """The software that produced the bundle."""
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "scientific_methods_digest": IMPLEMENTATION_DIGEST,
        "image_digest": os.environ.get("IMAGE_DIGEST") or None,
    }


def dump_command(
    database_url: URL, *, snapshot: str, output: str, client: tuple[str, ...] = ("pg_dump",)
) -> list[str]:
    """Argv for a custom-format dump of exactly the exported snapshot, credentials excluded.

    Raises:
        OperatorDatabaseError: The URL query names a secret parameter.
    """
    if not snapshot.strip():
        raise ValueError("an exported snapshot identifier is required")
    if database_url.password is None:
        raise ValueError("the database URL must carry the role password for PGPASSWORD")
    sanitized = client_dbname(database_url)
    return [
        *client,
        "--format=custom",
        "--no-owner",
        f"--snapshot={snapshot}",
        f"--file={output}",
        "--dbname",
        sanitized,
    ]


def export_snapshot(db: Session) -> str:
    """Export the open transaction's snapshot for a matching ``pg_dump``."""
    return db.execute(text("SELECT pg_export_snapshot()")).scalar_one()


def publish_bundle(
    staging: Path,
    output: Path,
    *,
    backup_id: UUID,
    started_at: datetime,
    window_seconds: int,
    context: dict,
    admitted: dict,
    storage_root: Path,
    source_address: str,
    exclusion_held: bool,
    inventory: tuple[str, int, int],
    unavailable: list[str],
    checkpoint: Checkpoint,
) -> dict:
    """Make every staged directory durable, write ``backup.json`` last and rename into place.

    ``pg_dump`` already fsyncs its custom archive; the explicit dump fsync here only makes
    this publication self-contained.
    """
    checkpoint()
    dump_digest, dump_bytes = file_sha256(staging / DUMP_NAME, checkpoint=checkpoint)
    inventory_digest, count, total = inventory
    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "backup_id": str(backup_id),
        "started_at": started_at.isoformat(),
        "completed_at": utc_now().isoformat(),
        "window_seconds": window_seconds,
        "exclusion_held": exclusion_held,
        "storage_root": str(storage_root),
        "source_address": source_address,
        "build": build_identity(),
        "admitted": admitted,
        "source": context,
        "dump": {"file": DUMP_NAME, "sha256": dump_digest, "bytes": dump_bytes},
        "files": {
            "inventory": FILES_NAME,
            "inventory_sha256": inventory_digest,
            "count": count,
            "bytes": total,
            "required_closure_complete": True,
            "unavailable_unpinned": sorted(unavailable),
        },
    }
    manifest["bundle_digest"] = readiness_digest(manifest)
    payload = json.dumps(manifest, indent=2, sort_keys=True)
    descriptor = os.open(staging / DUMP_NAME, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    checkpoint()
    with os.fdopen(
        os.open(staging / MANIFEST_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    fsync_tree(staging, checkpoint=checkpoint)
    checkpoint()
    os.rename(staging, output)
    fsync_directory(output.parent)
    return manifest


def read_bundle_manifest(bundle: Path, *, checkpoint: Checkpoint = lambda: None) -> dict:
    """Load and re-verify a bundle's manifest, dump and inventory digests.

    Raises:
        RetainedBackupError: The manifest is missing, its own digest does not match, or the
            dump or inventory bytes differ from what it recorded.
    """
    path = bundle / MANIFEST_NAME
    if not path.is_file():
        raise RetainedBackupError("bundle has no completed backup.json")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    claimed = manifest.pop("bundle_digest", None)
    if claimed != readiness_digest(manifest):
        raise RetainedBackupError("backup.json digest does not match its content")
    manifest["bundle_digest"] = claimed
    dump_digest, dump_bytes = file_sha256(bundle / DUMP_NAME, checkpoint=checkpoint)
    if (dump_digest, dump_bytes) != (manifest["dump"]["sha256"], manifest["dump"]["bytes"]):
        raise RetainedBackupError("database.dump differs from the bundle manifest")
    inventory_digest, _ = file_sha256(bundle / FILES_NAME, checkpoint=checkpoint)
    if inventory_digest != manifest["files"]["inventory_sha256"]:
        raise RetainedBackupError("files.jsonl differs from the bundle manifest")
    if manifest["files"]["count"] > MAX_BUNDLE_FILES:
        raise RetainedBackupError("retained_bundle_too_many_files")
    return manifest


def iterate_inventory(bundle: Path) -> Iterator[CopiedFile]:
    """Yield the copied files a bundle lists, one line at a time."""
    with open(bundle / FILES_NAME, encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            yield CopiedFile(
                record["key"],
                record["role"],
                record["sha256"],
                record["bytes"],
                record["expected_sha256"],
            )
