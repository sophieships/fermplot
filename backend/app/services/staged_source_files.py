"""Staged source files: who can see one, the upload that consumes it, and its expiry."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, Connection, Engine, delete, false, func, select
from sqlalchemy.orm import Session

from app.core.clock import statement_time, transaction_time
from app.core.listing import keyset_page
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    DataSource,
    SourceProfileRevision,
    StagedSourceFile,
    UploadedFile,
)
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    retained_file_exclusion,
    storage_transaction,
)

logger = logging.getLogger(__name__)

STAGED_FILE_LIFETIME = timedelta(days=7)
LAYOUT_NOT_MATCHED = "layout_not_matched"

StagedDuplicate = Literal["staged", "ingested"]


@dataclass(frozen=True)
class StagedBytes:
    """The bytes a staged file id names: the staged file, or the upload that consumed it."""

    id: UUID
    name: str
    size: int
    file_path: str
    reservation_id: UUID | None


def visible_staged_file(
    db: Session, workspace_id: UUID, staged_file_id: UUID, *, for_update: bool = False
) -> StagedSourceFile:
    """Return the workspace's unexpired staged file, or refuse it as not visible."""
    statement = select(StagedSourceFile).where(
        StagedSourceFile.id == staged_file_id,
        StagedSourceFile.workspace_id == workspace_id,
        StagedSourceFile.expires_at > statement_time(),
    )
    row = db.scalar(statement.with_for_update() if for_update else statement)
    if row is None:
        raise NotVisible()
    return row


def matches_revision(row: StagedSourceFile, revision: SourceProfileRevision) -> bool:
    """Return whether the staged file's stored layout fingerprint is the revision's."""
    return row.layout_fingerprint is not None and row.layout_fingerprint == (
        revision.layout_fingerprint
    )


def _listed(
    db: Session, workspace_id: UUID, revision_id: UUID | None
) -> list[ColumnElement[bool]]:
    """Return the filter of the workspace's unexpired staged files, of a revision's layout if named.

    Raises:
        NotVisible: No revision in the workspace has ``revision_id``.
    """
    criteria = [
        StagedSourceFile.workspace_id == workspace_id,
        StagedSourceFile.expires_at > statement_time(),
    ]
    if revision_id is None:
        return criteria
    revision = db.scalar(
        select(SourceProfileRevision).where(
            SourceProfileRevision.id == revision_id,
            SourceProfileRevision.workspace_id == workspace_id,
        )
    )
    if revision is None:
        raise NotVisible()
    return [
        *criteria,
        StagedSourceFile.layout_fingerprint == revision.layout_fingerprint
        if revision.layout_fingerprint is not None
        else false(),
    ]


def read_staged_files(
    db: Session,
    workspace_id: UUID,
    *,
    limit: int,
    cursor: str | None,
    revision_id: UUID | None = None,
) -> tuple[list[StagedSourceFile], str | None]:
    """List the workspace's unexpired staged files newest first behind a scoped cursor.

    With a ``revision_id``, only the files whose stored layout fingerprint is that
    revision's.

    Raises:
        NotVisible: No revision in the workspace has ``revision_id``.
    """
    scope = f"source_files:{workspace_id}"
    return keyset_page(
        db,
        select(StagedSourceFile).where(*_listed(db, workspace_id, revision_id)),
        scope=scope if revision_id is None else f"{scope}:{revision_id}",
        cursor=cursor,
        limit=limit,
        moment=StagedSourceFile.created_at,
        identity=StagedSourceFile.id,
    )


def count_staged_files(db: Session, workspace_id: UUID, revision_id: UUID) -> int:
    """Count the staged files :func:`read_staged_files` lists for ``revision_id``.

    Raises:
        NotVisible: No revision in the workspace has ``revision_id``.
    """
    criteria = _listed(db, workspace_id, revision_id)
    return db.execute(
        select(func.count()).select_from(StagedSourceFile).where(*criteria)
    ).scalar_one()


def staged_duplicates(
    db: Session, workspace_id: UUID, rows: Sequence[StagedSourceFile]
) -> dict[UUID, StagedDuplicate]:
    """Name each staged file whose bytes a data source holds, or an earlier staged file does."""
    digests = {row.sha256 for row in rows}
    ingested = set(
        db.scalars(
            select(DataSource.checksum).where(
                DataSource.workspace_id == workspace_id, DataSource.checksum.in_(digests)
            )
        )
    )
    first = {
        sha256: staged_id
        for sha256, staged_id in db.execute(
            select(StagedSourceFile.sha256, StagedSourceFile.id)
            .where(
                StagedSourceFile.workspace_id == workspace_id,
                StagedSourceFile.sha256.in_(digests),
                StagedSourceFile.expires_at > statement_time(),
            )
            .distinct(StagedSourceFile.sha256)
            .order_by(StagedSourceFile.sha256, StagedSourceFile.created_at, StagedSourceFile.id)
        )
    }
    found: dict[UUID, StagedDuplicate] = {}
    for row in rows:
        if row.sha256 in ingested:
            found[row.id] = "ingested"
        elif first.get(row.sha256, row.id) != row.id:
            found[row.id] = "staged"
    return found


def staged_bytes(db: Session, workspace_id: UUID, staged_file_id: UUID) -> StagedBytes:
    """Return what a promotion reads: the staged file, or the upload a promotion made of it.

    A consumed id resolves to its upload's durable bytes so a retried promotion can replay
    its committed receipt; a new promotion of it is refused when it claims the file.
    """
    try:
        row = visible_staged_file(db, workspace_id, staged_file_id)
    except NotVisible:
        uploaded = db.scalar(
            select(UploadedFile).where(
                UploadedFile.id == staged_file_id, UploadedFile.workspace_id == workspace_id
            )
        )
        if uploaded is None or uploaded.file_path is None:
            raise
        return StagedBytes(
            uploaded.id, uploaded.filename, uploaded.file_size, uploaded.file_path, None
        )
    return StagedBytes(row.id, row.original_name, row.size_bytes, row.file_path, row.reservation_id)


def claim_staged_file(
    db: Session, workspace_id: UUID, staged_file_id: UUID | None
) -> StagedSourceFile | None:
    """Lock the staged file an upload is promoting, before its command reads anything else.

    The upload's command deletes the returned row where it inserts the upload.

    Raises:
        Refusal: ``409 staged_file_consumed`` when an upload already consumed it.
        NotVisible: The staged file is gone, expired or in another workspace.
    """
    if staged_file_id is None:
        return None
    try:
        return visible_staged_file(db, workspace_id, staged_file_id, for_update=True)
    except NotVisible:
        consumed = select(UploadedFile.id).where(
            UploadedFile.id == staged_file_id, UploadedFile.workspace_id == workspace_id
        )
        if db.scalar(consumed) is not None:
            raise Refusal(RefusalKind.CONFLICT, "staged_file_consumed") from None
        raise


def release_staged_file(
    bind: Engine | Connection, storage_root: Path, file_path: str, reservation_id: UUID | None
) -> None:
    """Remove a deleted staged file's bytes and return its reservation's charge.

    A failure leaves the reservation active, and the upload reconciler later removes the
    row-less writer's files and releases it.
    """
    path = storage_root / file_path
    try:
        with retained_file_exclusion(storage_root, (path,)):
            path.unlink(missing_ok=True)
        abandon_retained_upload(
            bind, reservation_id, cleaned_paths=(path,), storage_root=storage_root
        )
    except (OSError, RetainedStorageError):
        logger.warning("Staged source file %s requires reconciliation", file_path, exc_info=True)


def sweep_expired_staged_files(bind: Engine, storage_root: Path) -> list[str]:
    """Delete every expired staged file and release its bytes, returning their paths.

    A row an in-flight promotion has locked is left for the next sweep.
    """
    with storage_transaction(bind) as db:
        unheld = (
            select(StagedSourceFile.id)
            .where(StagedSourceFile.expires_at <= transaction_time())
            .with_for_update(skip_locked=True)
        )
        expired = db.execute(
            delete(StagedSourceFile)
            .where(StagedSourceFile.id.in_(unheld))
            .returning(StagedSourceFile.file_path, StagedSourceFile.reservation_id)
        ).all()
    for file_path, reservation_id in expired:
        release_staged_file(bind, storage_root, file_path, reservation_id)
    return [file_path for file_path, _ in expired]
