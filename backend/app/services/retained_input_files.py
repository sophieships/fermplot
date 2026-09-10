"""Private immutable chunk files and bounded original-source verification."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from app.services.retained_storage import RetainedStorageError, _open_descriptor, _safe_path

MAX_CHUNK_BYTES = 4 * 1024**2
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
        digest = hashlib.sha256()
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


def read_retained_chunk(
    storage_root: Path,
    storage_key: str,
    expected_sha256: str,
    *,
    checkpoint: Callable[[], None],
) -> bytes:
    """Read and authenticate one bounded chunk without following a substituted path."""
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
        if hashlib.sha256(payload).hexdigest() != expected_sha256:
            raise RetainedStorageError("retained_digest_mismatch")
        return bytes(payload)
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


def _fsync_directory(path: Path) -> None:
    descriptor = _open_descriptor(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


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
    digest = hashlib.sha256(payload).hexdigest()
    directory = storage_root
    for part in (".scientific-inputs", str(workspace_id), digest[:2]):
        directory = _safe_path(directory / part, storage_root)
        directory.mkdir(mode=0o700, exist_ok=True)
        _fsync_directory(directory.parent)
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
            _fsync_directory(directory)
        finally:
            temporary.unlink()
            _fsync_directory(directory)
    return verify_retained_file(storage_root, key, digest, checkpoint=checkpoint)
