"""The staged upload file on the retained volume, from validation to publication or cleanup."""

import logging
import os
import shutil
import tempfile
import uuid
import zipfile
from collections.abc import Callable, Generator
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
from app.kernel.refusals import NotVisible, Refusal
from app.models.domain import AuditAction, StagedSourceFile, TargetType, UploadedFile
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.file_kind_inference import FILE_KIND_SAMPLE_BYTES
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    finish_retained_upload,
    fsync_directory,
    record_failed_cleanup,
    reserve_retained_upload,
    retained_file_exclusion,
)
from app.services.staged_source_files import StagedBytes
from app.services.upload_storage import build_durable_upload_path

logger = logging.getLogger(__name__)

ZIP_LOCAL_HEADER = b"PK\x03\x04"
STREAM_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, kw_only=True)
class UploadRequest:
    """What an upload's receipt compares: its bytes, name and reading, and the rows it names.

    ``staged_file_id`` is the staged source file a promotion consumes in the upload's
    command, and ``source_profile_revision_id`` the revision whose layout it is read under.
    """

    safe_name: str
    checksum: str
    interpretation: SourceInterpretation
    file_kind: str
    staged_file_id: uuid.UUID | None = None
    source_profile_revision_id: uuid.UUID | None = None
    new_run_name: str | None = None

    def references(self) -> dict[str, str]:
        """Return the staged file and the revision this upload names, for the request hash."""
        named = {
            "staged_file_id": self.staged_file_id,
            "new_run_name": self.new_run_name,
            "source_profile_revision_id": self.source_profile_revision_id,
        }
        return {key: str(value) for key, value in named.items() if value is not None}


@dataclass(frozen=True, kw_only=True)
class StagedUpload(UploadRequest):
    """A streamed, hashed upload waiting under its storage root to be published.

    ``file_id`` names the reservation, the uploaded file, the data source and the owner
    directory at once. ``created_paths`` collects every path written for the upload so
    an abandoned reservation can name what was cleaned up.
    """

    file_id: str
    path: Path
    source_kind: str
    storage_root: Path
    created_paths: list[Path] = field(default_factory=list)


def sync_staged_upload(staged: Path) -> None:
    """Flush the staged bytes to disk before any transaction waits on them."""
    with staged.open("rb") as handle:
        os.fsync(handle.fileno())


def publish_staged_upload(staged: Path, destination: Path, storage_root: Path) -> None:
    """Move a synced staged upload to its destination and make the rename durable."""
    os.rename(staged, destination)
    fsync_directory(destination.parent)
    fsync_directory(storage_root)


def inbox_metadata(claimed: StagedSourceFile | None) -> dict[str, dict[str, object]]:
    """Keep the watched path and version without retaining the sender's folder details."""
    if claimed is None or claimed.inbox is None:
        return {}
    return {"inbox": {key: claimed.inbox[key] for key in ("path_id", "version")}}


def new_uploaded_file(
    db: Session,
    staged: StagedUpload,
    workspace_id: uuid.UUID,
    timezone: str | None,
    claimed: StagedSourceFile | None = None,
) -> UploadedFile:
    """Insert the processing upload row that every source of a staged upload names."""
    metadata = inbox_metadata(claimed)
    if claimed is not None:
        db.delete(claimed)
    uploaded = UploadedFile(
        id=uuid.UUID(staged.file_id),
        workspace_id=workspace_id,
        filename=staged.safe_name,
        file_size=staged.path.stat().st_size,
        status="processing",
        upload_metadata={
            **metadata,
            "file_kind": staged.file_kind,
            "timezone": timezone,
            "interpretation": staged.interpretation.as_dict(),
        },
    )
    db.add(uploaded)
    db.flush()
    return uploaded


def publish_uploaded_file(staged: StagedUpload, uploaded: UploadedFile) -> Path:
    """Move the staged bytes to the upload's durable path, record it, and return it.

    A publication that fails removes what it moved, since the caller has no path to clean.
    """
    stored_path = build_durable_upload_path(
        str(uploaded.id), staged.safe_name, storage_root=staged.storage_root
    )
    staged.created_paths.append(stored_path)
    try:
        publish_staged_upload(staged.path, stored_path, staged.storage_root)
    except BaseException:
        cleanup_upload_file(stored_path, uploaded.workspace_id, staged.file_id, staged.storage_root)
        raise
    uploaded.file_path = f"{uploaded.id}/{staged.safe_name}"
    uploaded.file_size = stored_path.stat().st_size
    return stored_path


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
) -> bool:
    """Unlink a temporary or failed upload file and its empty owner directory.

    Returns False when the file stays, after one transaction has recorded its path on the
    upload's reservation and written a ``cleanup_failed`` audit row saying why.
    """
    if path is None:
        return True

    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        relative = path.relative_to(storage_root).as_posix()
        db = SessionLocal()
        try:
            record_failed_cleanup(db, workspace_id, uuid.UUID(file_id), relative)
            log_event(
                db,
                ctx=AuditContext.system(),
                action=AuditAction.DELETE,
                target_type=TargetType.UPLOAD,
                target_id=file_id,
                workspace_id=workspace_id,
                after={
                    "outcome": "cleanup_failed",
                    "path": relative,
                    "errno": exc.errno,
                    "error": type(exc).__name__,
                },
                strict=True,
            )
            db.commit()
        finally:
            db.close()
        return False

    owner = path.parent
    if owner.parent.resolve() != storage_root.resolve():
        return True
    try:
        owner.rmdir()
    except OSError:
        # The reconciler treats a leftover owner directory as cleaned up, and raising here
        # would replace the failed upload's own error.
        pass
    return True


def remove_promoted_staged_copy(
    path: Path, workspace_id: uuid.UUID, file_id: str, storage_root: Path
) -> bool:
    """Unlink a promoted upload's staged copy under its file lock, returning whether it is gone.

    A copy that stays keeps the upload's reservation active, and the upload reconciler
    removes it before it publishes.
    """
    try:
        with retained_file_exclusion(storage_root, (path,)):
            if not cleanup_upload_file(path, workspace_id, file_id, storage_root):
                return False
            fsync_directory(path.parent)
    except (OSError, RetainedStorageError):
        logger.warning("Staged copy of upload %s requires reconciliation", file_id, exc_info=True)
        return False
    return True


class _HashingWriter:
    """Write-through file wrapper that updates a hash as bytes stream to disk."""

    def __init__(
        self, destination: IO[bytes], hasher: Sha256Stream, max_bytes: int, sample: bytearray | None
    ) -> None:
        self._destination = destination
        self._hasher = hasher
        self._max_bytes = max_bytes
        self._written = 0
        self.sample = sample

    def write(self, chunk: bytes) -> int:
        self._written += len(chunk)
        if self._written > self._max_bytes:
            raise HTTPException(413, detail={"code": "upload_too_large"})
        if self.sample is not None and self._written <= FILE_KIND_SAMPLE_BYTES:
            self.sample.extend(chunk)
        self._hasher.update(chunk)
        return self._destination.write(chunk)


def upload_checksum(file: UploadFile) -> str:
    """Return the SHA-256 of an upload's bytes as they were received, storing nothing."""
    hasher = Sha256Stream()
    file.file.seek(0)
    while chunk := file.file.read(STREAM_CHUNK_SIZE):
        hasher.update(chunk)
    file.file.seek(0)
    return hasher.hexdigest()


def stream_upload_to_disk(
    file: UploadFile, destination: IO[bytes], *, max_bytes: int, sample: bytearray | None = None
) -> str:
    """Stream an uploaded file to disk while computing a SHA-256 checksum."""
    hasher = Sha256Stream()
    file.file.seek(0)
    shutil.copyfileobj(
        file.file,
        _HashingWriter(destination, hasher, max_bytes, sample),
        length=STREAM_CHUNK_SIZE,
    )
    destination.flush()
    file.file.seek(0)
    return hasher.hexdigest()


@contextmanager
def upload_file_exclusion(storage_root: Path) -> Generator[None]:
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
    except Exception:  # accounting runs after the commit and must not fail it
        logger.warning(
            "Committed upload reservation %s requires reconciliation", reservation_id, exc_info=True
        )


@contextmanager
def open_staged_source(storage_root: Path, staged: StagedBytes) -> Generator[UploadFile]:
    """Open a staged file's bytes as the upload its promotion streams.

    Raises:
        NotVisible: When the staged bytes are gone from the volume.
    """
    try:
        handle = (storage_root / staged.file_path).open("rb")
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    with handle:
        yield UploadFile(handle, size=staged.size, filename=staged.name)


@dataclass(frozen=True)
class StreamedUpload:
    """An upload's bytes streamed and synced beside its reservation, not yet published."""

    path: Path
    checksum: str
    created_paths: list[Path]
    sample: bytes


def promote_upload[Payload](
    db: Session,
    *,
    file: UploadFile,
    file_id: str,
    workspace_id: uuid.UUID,
    staged_source: StagedBytes | None,
    storage_root: Path,
    max_bytes: int,
    queue: Callable[[StreamedUpload], tuple[Payload, Path | None]],
) -> Payload:
    """Stream an upload onto the volume, run its command, and settle its bytes and charge.

    ``queue`` runs the command and returns its answer with the path it published, if any.
    A new file reserves its bytes first and returns the reservation when nothing is
    published; a staged source keeps the reservation it was staged under, and its staged
    copy is removed once the command publishes, before the reservation is published.

    Raises:
        HTTPException: ``409`` with the volume's code, a refusal of the command, or ``500``
            when the upload fails otherwise.
    """
    temp_path: Path | None = None
    published = False
    created_paths: list[Path] = []
    reservation_id = None
    with upload_file_exclusion(storage_root):
        try:
            if staged_source is None:
                reservation_id = reserve_retained_upload(
                    db.get_bind(),
                    workspace_id=workspace_id,
                    request_id=uuid.UUID(file_id),
                    max_bytes=file.size if file.size is not None else max_bytes,
                    storage_root=storage_root,
                )
            else:
                reservation_id = staged_source.reservation_id
            with tempfile.NamedTemporaryFile(
                dir=storage_root, prefix=f"{file_id}_", suffix=".csv.tmp", delete=False
            ) as buffer:
                temp_path = Path(buffer.name)
                created_paths.append(temp_path)
                sample = bytearray()
                checksum = stream_upload_to_disk(file, buffer, max_bytes=max_bytes, sample=sample)
                if buffer.tell() != len(sample):
                    sample.clear()
            sync_staged_upload(temp_path)
            payload, stored_path = queue(
                StreamedUpload(temp_path, checksum, created_paths, bytes(sample))
            )
            published = stored_path is not None
            if stored_path is not None and (
                staged_source is None
                or remove_promoted_staged_copy(
                    storage_root / staged_source.file_path, workspace_id, file_id, storage_root
                )
            ):
                finish_upload_accounting(db, reservation_id, stored_path, storage_root)
            return payload
        except RetainedStorageError as exc:
            db.rollback()
            raise HTTPException(409, detail={"code": exc.code}) from exc
        except (HTTPException, Refusal):
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            logger.exception("Upload failed for file %s", file.filename)
            raise HTTPException(500, "Upload failed") from exc
        finally:
            cleanup_upload_file(temp_path, workspace_id, file_id, storage_root)
            if not published and staged_source is None:
                try:
                    abandon_retained_upload(
                        db.get_bind(),
                        reservation_id,
                        cleaned_paths=tuple(created_paths),
                        storage_root=storage_root,
                    )
                except Exception:  # cleanup runs on failure and must not replace the original error
                    logger.warning(
                        "Unpublished upload reservation %s requires reconciliation",
                        reservation_id,
                        exc_info=True,
                    )
