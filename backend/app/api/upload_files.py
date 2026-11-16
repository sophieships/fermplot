"""The staged upload file on the retained volume, from validation to publication or cleanup."""

import logging
import os
import shutil
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import magic
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.digests import Sha256Stream
from app.core.source_interpretation import SourceInterpretation
from app.db.database import SessionLocal
from app.models.domain import AuditAction, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.retained_storage import (
    RetainedStorageError,
    finish_retained_upload,
    fsync_directory,
    retained_file_exclusion,
)

logger = logging.getLogger(__name__)

ZIP_LOCAL_HEADER = b"PK\x03\x04"
STREAM_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class StagedUpload:
    """A streamed, hashed upload waiting under its storage root to be published.

    ``file_id`` names the reservation, the uploaded file, the data source and the owner
    directory at once. ``created_paths`` collects every path written for the upload so
    an abandoned reservation can name what was cleaned up. ``staged_file_id`` is the staged
    source file a promotion consumes in the upload's command, and
    ``source_profile_revision_id`` the approved revision whose layout it is read under.
    """

    file_id: str
    safe_name: str
    path: Path
    checksum: str
    interpretation: SourceInterpretation
    file_kind: str
    source_kind: str
    storage_root: Path
    created_paths: list[Path] = field(default_factory=list)
    staged_file_id: uuid.UUID | None = None
    source_profile_revision_id: uuid.UUID | None = None

    def references(self) -> dict[str, str]:
        """Return the staged file and the revision this upload names, for the request hash."""
        named = {
            "staged_file_id": self.staged_file_id,
            "source_profile_revision_id": self.source_profile_revision_id,
        }
        return {key: str(value) for key, value in named.items() if value is not None}


def sync_staged_upload(staged: Path) -> None:
    """Flush the staged bytes to disk before any transaction waits on them."""
    with staged.open("rb") as handle:
        os.fsync(handle.fileno())


def publish_staged_upload(staged: Path, destination: Path, storage_root: Path) -> None:
    """Move a synced staged upload to its destination and make the rename durable."""
    os.rename(staged, destination)
    fsync_directory(destination.parent)
    fsync_directory(storage_root)


def validate_mime_type(file: UploadFile, allowed_mime_types: set[str]) -> str:
    """Return the file's MIME type as libmagic detects it, refusing one not allowed."""
    header = file.file.read(2048)
    file.file.seek(0)

    detected_mime = magic.from_buffer(header, mime=True)
    if detected_mime not in allowed_mime_types:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported media type: {detected_mime}. Expected CSV file.",
        )
    return detected_mime


def validate_zip_upload(file: UploadFile) -> None:
    """Refuse an upload that is not a ZIP archive from its first byte."""
    # libmagic names a ZIP from its central directory, which the 2 KiB prefix it is given
    # does not reach once the archive is larger than that.
    signature = file.file.read(len(ZIP_LOCAL_HEADER))
    file.file.seek(0)
    is_zip = signature == ZIP_LOCAL_HEADER and zipfile.is_zipfile(file.file)
    file.file.seek(0)
    if not is_zip:
        raise HTTPException(status_code=415, detail="Unsupported media type. Expected ZIP file.")


def cleanup_upload_file(
    path: Path | None, workspace_id: uuid.UUID, file_id: str, storage_root: Path
) -> None:
    """Unlink a temporary or failed upload file and its empty owner directory."""
    if path is None:
        return

    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        audit_db = SessionLocal()
        try:
            log_event(
                audit_db,
                ctx=AuditContext.system(),
                action=AuditAction.DELETE,
                target_type=TargetType.UPLOAD,
                target_id=file_id,
                workspace_id=workspace_id,
                after={
                    "outcome": "cleanup_failed",
                    "path": path.relative_to(storage_root).as_posix(),
                    "errno": exc.errno,
                    "error": type(exc).__name__,
                },
                strict=True,
            )
            audit_db.commit()
        finally:
            audit_db.close()
        return

    owner = path.parent
    if owner.parent.resolve() != storage_root.resolve():
        return
    try:
        owner.rmdir()
    except OSError:
        # The reconciler treats a leftover owner directory as cleaned up, and raising here
        # would replace the failed upload's own error.
        return


class _HashingWriter:
    """Write-through file wrapper that updates a hash as bytes stream to disk."""

    def __init__(self, destination: IO[bytes], hasher: Sha256Stream, max_bytes: int):
        self._destination = destination
        self._hasher = hasher
        self._max_bytes = max_bytes
        self._written = 0

    def write(self, chunk: bytes) -> int:
        self._written += len(chunk)
        if self._written > self._max_bytes:
            raise HTTPException(413, detail={"code": "upload_too_large"})
        self._hasher.update(chunk)
        return self._destination.write(chunk)

    def flush(self) -> None:
        self._destination.flush()


def stream_upload_to_disk(file: UploadFile, destination: IO[bytes], *, max_bytes: int) -> str:
    """Stream an uploaded file to disk while computing a SHA-256 checksum."""
    hasher = Sha256Stream()
    file.file.seek(0)
    shutil.copyfileobj(
        file.file,
        _HashingWriter(destination, hasher, max_bytes),
        length=STREAM_CHUNK_SIZE,
    )
    destination.flush()
    file.file.seek(0)
    return hasher.hexdigest()


@contextmanager
def upload_file_exclusion(storage_root: Path) -> Iterator[None]:
    """Hold the retained volume's writer exclusion, refusing with its code when busy."""
    try:
        with retained_file_exclusion(storage_root):
            yield
    except RetainedStorageError as exc:
        raise HTTPException(409, detail={"code": exc.code}) from exc


def finish_upload_accounting(
    db: Session, reservation_id: uuid.UUID | None, path: Path, storage_root: Path
) -> None:
    """Publish a committed upload's reservation, leaving a failure to the reconciler."""
    try:
        finish_retained_upload(
            db.get_bind(),
            reservation_id,
            retained_paths=(path,),
            storage_root=storage_root,
        )
    except Exception:  # noqa: BLE001 - accounting runs after the commit and must not fail it
        logger.warning(
            "Committed upload reservation %s requires reconciliation", reservation_id, exc_info=True
        )
