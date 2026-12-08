"""Private immutable chunk files and bounded original-source verification."""

from __future__ import annotations

import os
import re
import stat
import tempfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import Engine, select

from app.core.authorization import active_workspace, assert_live_response_authority
from app.core.digests import Sha256Stream, sha256_hex
from app.models.domain import ScientificBlob
from app.schemas.auth import Principal
from app.services.retained_storage import (
    RetainedStorageError,
    _open_descriptor,
    _safe_path,
    _uncommitted_chunk_installs,
    fsync_directory,
    lock_scientific_reservation,
    retained_file_exclusion,
    storage_transaction,
)

MAX_CHUNK_BYTES = 4 * 1024**2
MAX_CHUNKS = 512
CHUNK_FORMAT_VERSION = 2
CHUNK_COMPRESSION_LEVEL = 6
COPY_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class RetainedFile:
    """A verified private file and the filesystem identity observed while hashing it."""

    storage_key: str
    sha256: str
    byte_length: int
    device: int
    inode: int
    mtime_ns: int
    ctime_ns: int


def retained_relative_key(path: str | Path, *, storage_root: Path) -> str:
    """Normalize either persisted upload path representation to a safe portable key."""
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = storage_root / candidate
    return str(_safe_path(candidate, storage_root).relative_to(storage_root.absolute()))


def _identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def verify_retained_file(
    storage_root: Path,
    storage_key: str,
    expected_sha256: str,
    *,
    checkpoint: Callable[[], None],
) -> RetainedFile:
    """Hash a regular retained file with bounded reads and reject concurrent mutation."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise RetainedStorageError("retained_digest_invalid")
    if Path(storage_key).is_absolute():
        raise RetainedStorageError("retained_path_invalid")
    path = _safe_path(storage_root / storage_key, storage_root)
    descriptor = _open_descriptor(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise RetainedStorageError("retained_path_invalid")
        digest = Sha256Stream()
        while True:
            checkpoint()
            chunk = os.read(descriptor, COPY_BYTES)
            if not chunk:
                break
            digest.update(chunk)
        after = os.fstat(descriptor)
        if _identity(before) != _identity(after) or _identity(after) != _identity(path.stat()):
            raise RetainedStorageError("retained_file_changed")
        if digest.hexdigest() != expected_sha256:
            raise RetainedStorageError("retained_digest_mismatch")
        return RetainedFile(
            storage_key=storage_key,
            sha256=expected_sha256,
            byte_length=after.st_size,
            device=after.st_dev,
            inode=after.st_ino,
            mtime_ns=after.st_mtime_ns,
            ctime_ns=after.st_ctime_ns,
        )
    finally:
        os.close(descriptor)


def encode_chunk(records: bytes) -> tuple[int, bytes]:
    """Return the format version and the bytes that store a chunk of canonical records."""
    return CHUNK_FORMAT_VERSION, zlib.compress(records, CHUNK_COMPRESSION_LEVEL)


def stored_bound(record_bytes: int) -> int:
    """Return the most an attempt's chunks can store for ``record_bytes`` of records.

    Each chunk stores at most zlib's ``compressBound`` of its records, which holds for the
    default window and memory level ``zlib.compress`` uses.
    """
    proportional = (record_bytes >> 12) + (record_bytes >> 14) + (record_bytes >> 25)
    return record_bytes + proportional + 13 * MAX_CHUNKS


def _decode_chunk(stored: bytes, format_version: int) -> bytes:
    if format_version == 1:
        return stored
    decoder = zlib.decompressobj()
    try:
        # One byte past the ceiling: output that fills it exactly can stop short of the end.
        records = decoder.decompress(stored, MAX_CHUNK_BYTES + 1)
    except zlib.error:
        raise RetainedStorageError("retained_chunk_encoding") from None
    if len(records) > MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_chunk_size")
    if not decoder.eof or decoder.unused_data:
        raise RetainedStorageError("retained_chunk_encoding")
    return records


def read_retained_chunk(
    storage_root: Path,
    storage_key: str,
    expected_sha256: str,
    format_version: int,
    *,
    checkpoint: Callable[[], None],
) -> bytes:
    """Read, authenticate and decode one chunk without following a substituted path.

    The digest covers the stored bytes, so a chunk is authenticated before it is decoded,
    and decoding refuses records past ``MAX_CHUNK_BYTES`` before it produces them.
    """
    if Path(storage_key).is_absolute():
        raise RetainedStorageError("retained_path_invalid")
    path = _safe_path(storage_root / storage_key, storage_root)
    descriptor = _open_descriptor(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_CHUNK_BYTES:
            raise RetainedStorageError("retained_chunk_size")
        payload = bytearray()
        while True:
            checkpoint()
            chunk = os.read(descriptor, COPY_BYTES)
            if not chunk:
                break
            payload.extend(chunk)
            if len(payload) > MAX_CHUNK_BYTES:
                raise RetainedStorageError("retained_chunk_size")
        after = os.fstat(descriptor)
        if _identity(before) != _identity(after) or _identity(after) != _identity(path.stat()):
            raise RetainedStorageError("retained_file_changed")
        stored_bytes = bytes(payload)
        if sha256_hex(stored_bytes) != expected_sha256:
            raise RetainedStorageError("retained_digest_mismatch")
        return _decode_chunk(stored_bytes, format_version)
    finally:
        os.close(descriptor)


def assert_retained_file_unchanged(storage_root: Path, evidence: RetainedFile) -> None:
    """Fence a previously hashed source while holding its common file exclusion."""
    path = _safe_path(storage_root / evidence.storage_key, storage_root)
    value = path.stat()
    if not stat.S_ISREG(value.st_mode) or _identity(value) != (
        evidence.device,
        evidence.inode,
        evidence.byte_length,
        evidence.mtime_ns,
        evidence.ctime_ns,
    ):
        raise RetainedStorageError("retained_file_changed")


def install_retained_chunk(
    storage_root: Path,
    workspace_id: UUID,
    payload: bytes,
    *,
    checkpoint: Callable[[], None],
) -> RetainedFile:
    """Durably install one chunk under an outer reservation and file exclusion.

    The accounting service owns both guards. An existing digest target is verified,
    never replaced. A failed ledger transaction must retain its reservation charge.
    """
    if not 0 < len(payload) <= MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_chunk_limit")
    digest = sha256_hex(payload)
    directory = storage_root
    for part in (".scientific-inputs", str(workspace_id), digest[:2]):
        directory = _safe_path(directory / part, storage_root)
        directory.mkdir(mode=0o700, exist_ok=True)
        fsync_directory(directory.parent)
    destination = directory / digest
    key = str(destination.relative_to(storage_root.absolute()))
    if destination.exists():
        return verify_retained_file(storage_root, key, digest, checkpoint=checkpoint)
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".pending-", delete=False) as output:
        temporary = Path(output.name)
        try:
            for start in range(0, len(payload), COPY_BYTES):
                checkpoint()
                output.write(payload[start : start + COPY_BYTES])
            output.flush()
            os.fsync(output.fileno())
            os.link(temporary, destination, follow_symlinks=False)
            fsync_directory(directory)
        finally:
            temporary.unlink()
            fsync_directory(directory)
    return verify_retained_file(storage_root, key, digest, checkpoint=checkpoint)


def store_scientific_chunk(
    bind: Engine,
    actor: Principal,
    reservation_id: UUID,
    records: bytes,
    *,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> tuple[UUID, RetainedFile]:
    """Encode and durably install one chunk while its reservation protects its stored bytes."""
    if not 0 < len(records) <= MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_record_limit")
    format_version, payload = encode_chunk(records)
    if len(payload) > MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_chunk_limit")
    workspace_id = active_workspace(actor).id
    namespace = storage_root / ".scientific-inputs"
    digest = sha256_hex(payload)
    with retained_file_exclusion(storage_root, (namespace,)), storage_transaction(bind) as db:
        checkpoint()
        assert_live_response_authority(db, actor)
        capacity, budget, reservation = lock_scientific_reservation(
            db, workspace_id, reservation_id, storage_root=storage_root
        )
        existing = db.scalar(
            select(ScientificBlob).where(
                ScientificBlob.workspace_id == workspace_id,
                ScientificBlob.sha256 == digest,
            )
        )
        if existing is None:
            if reservation.remaining_bytes < len(payload):
                raise RetainedStorageError("retained_reservation_exhausted")
            _uncommitted_chunk_installs.add((reservation_id, digest))
        proof = install_retained_chunk(storage_root, workspace_id, payload, checkpoint=checkpoint)
        if existing is not None:
            if (
                existing.byte_length != proof.byte_length
                or existing.storage_key != proof.storage_key
            ):
                raise RetainedStorageError("retained_blob_identity_mismatch")
            return existing.id, proof
        blob_id = uuid4()
        db.add(
            ScientificBlob(
                id=blob_id,
                workspace_id=workspace_id,
                sha256=digest,
                byte_length=len(payload),
                storage_key=proof.storage_key,
                format_version=format_version,
                creating_reservation_id=reservation_id,
            )
        )
        reservation.remaining_bytes -= len(payload)
        capacity.reserved_bytes -= len(payload)
        budget.reserved_bytes -= len(payload)
        budget.accounted_bytes += len(payload)
    _uncommitted_chunk_installs.discard((reservation_id, digest))
    return blob_id, proof
