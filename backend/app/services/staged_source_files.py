"""Staged source files: who can see one, and its expiry."""

import logging
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import Connection, Engine, delete, select
from sqlalchemy.orm import Session

from app.core.clock import statement_time, transaction_time
from app.core.listing import keyset_page
from app.kernel.refusals import NotVisible
from app.models.domain import StagedSourceFile
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    retained_file_exclusion,
    storage_transaction,
)

logger = logging.getLogger(__name__)

STAGED_FILE_LIFETIME = timedelta(days=7)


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


def read_staged_files(
    db: Session, workspace_id: UUID, *, limit: int, cursor: str | None
) -> tuple[list[StagedSourceFile], str | None]:
    """List the workspace's unexpired staged files newest first behind a scoped cursor."""
    return keyset_page(
        db,
        select(StagedSourceFile).where(
            StagedSourceFile.workspace_id == workspace_id,
            StagedSourceFile.expires_at > statement_time(),
        ),
        scope=f"source_files:{workspace_id}",
        cursor=cursor,
        limit=limit,
        moment=StagedSourceFile.created_at,
        identity=StagedSourceFile.id,
    )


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
    """Delete every expired staged file and release its bytes, returning their paths."""
    with storage_transaction(bind) as db:
        expired = db.execute(
            delete(StagedSourceFile)
            .where(StagedSourceFile.expires_at <= transaction_time())
            .returning(StagedSourceFile.file_path, StagedSourceFile.reservation_id)
        ).all()
    for file_path, reservation_id in expired:
        release_staged_file(bind, storage_root, file_path, reservation_id)
    return [file_path for file_path, _ in expired]
