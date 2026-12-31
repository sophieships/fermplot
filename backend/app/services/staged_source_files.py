"""Staged source files: who can see one, the revisions it is taken under, its upload and expiry."""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Select,
    delete,
    exists,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import Subquery

from app.core.clock import statement_time, transaction_time
from app.core.env import env_int
from app.core.ingestion_status import INGESTION_FAILED, UploadedFileStatus
from app.core.layout_profile import LayoutRefusal, WorkbookContainer, parse_profile
from app.core.listing import keyset_page
from app.core.profiled_table import PARSER_VERSION
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    DataSource,
    IngestionJob,
    SourceProfileRevision,
    StagedSourceFile,
    StagedSourceFileLayout,
    UploadedFile,
)
from app.schemas.source_file_split import RUN_NAME_CHARS
from app.schemas.source_files import (
    ImportedSeriesRead,
    ImportedVersion,
    IngestedSourceRead,
    SourceFileRead,
)
from app.services.command_receipts import advisory_lock_key
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    retained_file_exclusion,
    storage_transaction,
)
from app.services.source_profile_tables import reviewed_files, revision_layout

logger = logging.getLogger(__name__)

STAGED_FILE_LIFETIME = timedelta(days=7)
LAYOUT_NOT_MATCHED = "layout_not_matched"

StagedDuplicate = Literal["staged", "ingested"]


@dataclass(frozen=True)
class TableLayout:
    """A table a file holds: its sheet, none in a delimited file, and its fingerprint."""

    sheet: str | None
    fingerprint: str


@dataclass(frozen=True)
class StagedBytes:
    """The bytes a staged file id names: the staged file, or the upload that consumed it."""

    id: UUID
    name: str
    size: int
    file_path: str
    reservation_id: UUID | None
    consumed: bool


def check_inbox_capacity(db: Session, workspace_id: UUID, size: int) -> None:
    """Serialize the count and publication of unreviewed arrivals within one workspace."""
    db.execute(select(func.pg_advisory_xact_lock(advisory_lock_key("folder-inbox", workspace_id))))
    count, used = db.execute(
        select(func.count(), func.coalesce(func.sum(StagedSourceFile.size_bytes), 0)).where(
            StagedSourceFile.workspace_id == workspace_id,
            StagedSourceFile.inbox.is_not(None),
            StagedSourceFile.expires_at > statement_time(),
        )
    ).one()
    files = env_int("INBOX_MAX_FILES", default=500, minimum=0, blank="default")
    capacity = env_int("INBOX_MAX_BYTES", default=2 * 1024**3, minimum=0, blank="default")
    if count >= files or used + size > capacity:
        raise Refusal(RefusalKind.CONFLICT, "inbox_full")


def with_import_history(
    db: Session, workspace_id: UUID, reads: list[SourceFileRead]
) -> list[SourceFileRead]:
    """Link arrivals to existing runs by identical content and by watched path."""
    paths = {row.inbox.path_id for row in reads if row.inbox}
    if not paths:
        return reads
    origin = UploadedFile.upload_metadata["inbox"]
    path = origin["path_id"].astext
    matches = db.execute(
        select(path, origin["version"].as_integer(), DataSource.run_id, UploadedFile.status)
        .join(DataSource, DataSource.uploaded_file_id == UploadedFile.id)
        .where(
            UploadedFile.workspace_id == workspace_id,
            DataSource.workspace_id == workspace_id,
            UploadedFile.status != UploadedFileStatus.FAILED,
            path.in_(paths),
        )
        .ext(distinct_on(path))
        .order_by(path, UploadedFile.created_at.desc(), UploadedFile.id, DataSource.id)
    )
    previous = {
        key: ImportedVersion(
            version=version, run_id=run, processing=status == UploadedFileStatus.PROCESSING
        )
        for key, version, run, status in matches
    }
    digests = {row.sha256 for row in reads if row.inbox and row.duplicate == "ingested"}
    copies = _ingested_matches(db, workspace_id, digests) if digests else {}
    for index, row in enumerate(reads):
        if row.inbox:
            copy = copies.get(row.sha256)
            inbox = row.inbox.model_copy(
                update={
                    "previous": previous.get(row.inbox.path_id),
                    "same_file": None if copy and copy.status == "failed" else copy,
                }
            )
            reads[index] = row.model_copy(update={"inbox": inbox})
    return reads


def lock_staged_layouts(db: Session, workspace_id: UUID, *, scanning: bool) -> None:
    """Keep the approval job's scan from missing stages that matched before approval."""
    key = advisory_lock_key("staged-layouts", workspace_id)
    lock = func.pg_advisory_xact_lock if scanning else func.pg_advisory_xact_lock_shared
    db.execute(select(lock(key)))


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


def new_run_name(
    db: Session, safe_name: str, revision_id: UUID | None, staged: StagedSourceFile | None
) -> str:
    """Return the name of a new run an upload names none for: the file's stem.

    A file read under a revision that names a sheet, from a staged workbook that held tables
    on more than one sheet, takes ``<stem> (<sheet>)``, the stem cut to keep it within a run
    name's bound. Called before the upload deletes the staged file, which deletes its tables.
    """
    stem = Path(safe_name).stem
    revision = None if revision_id is None else db.get(SourceProfileRevision, revision_id)
    if revision is None or staged is None:
        return stem
    container = revision_layout(revision).container
    if not isinstance(container, WorkbookContainer):
        return stem
    sheets = db.scalar(
        select(func.count(StagedSourceFileLayout.sheet.distinct())).where(
            StagedSourceFileLayout.staged_source_file_id == staged.id,
            StagedSourceFileLayout.workspace_id == staged.workspace_id,
        )
    )
    if (sheets or 0) < 2:
        return stem
    suffix = f" ({container.sheet})"
    return stem[: RUN_NAME_CHARS - len(suffix)] + suffix


def _holding(revision: SourceProfileRevision) -> ColumnElement[bool]:
    """Return the filter of staged files recorded as holding the table a revision reads."""
    if revision.layout_fingerprint is None:
        return false()
    profile = revision_layout(revision)
    container = profile.container
    layout = StagedSourceFileLayout
    return reviewed_files(revision, profile) & exists().where(
        layout.staged_source_file_id == StagedSourceFile.id,
        layout.workspace_id == StagedSourceFile.workspace_id,
        layout.layout_fingerprint == revision.layout_fingerprint,
        layout.sheet == container.sheet
        if isinstance(container, WorkbookContainer)
        else layout.sheet.is_(None),
    )


def matching_revision(
    db: Session, revision: SourceProfileRevision, staged_ids: Iterable[UUID]
) -> set[UUID]:
    """Return the staged files among ``staged_ids`` a batch or a split takes under a revision."""
    return set(
        db.scalars(
            select(StagedSourceFile.id).where(
                StagedSourceFile.id.in_(set(staged_ids)), _holding(revision)
            )
        )
    )


def _listed(db: Session, workspace_id: UUID, revision_id: UUID | None) -> list[ColumnElement[bool]]:
    """Return the filter of the workspace's unexpired staged files, those a revision takes if named.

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
    return [*criteria, _holding(revision)]


def read_staged_files(
    db: Session,
    workspace_id: UUID,
    *,
    limit: int,
    cursor: str | None,
    revision_id: UUID | None = None,
    inbox: bool = False,
    inbox_path: str | None = None,
) -> tuple[list[StagedSourceFile], str | None]:
    """List the workspace's unexpired staged files newest first behind a scoped cursor.

    With a ``revision_id``, only files recorded as holding the table that revision reads.

    Raises:
        NotVisible: No revision in the workspace has ``revision_id``.
    """
    scope = f"source_files:{workspace_id}"
    criteria = _listed(db, workspace_id, revision_id)
    if inbox_path is not None:
        criteria.append(StagedSourceFile.inbox["path_id"].astext == inbox_path)
        scope += f":inbox:{inbox_path}"
    elif inbox:
        criteria.append(StagedSourceFile.inbox.is_not(None))
        scope += ":inbox"
    return keyset_page(
        db,
        select(StagedSourceFile).where(*criteria),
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


def live_successors(
    checksums: set[str], *, workspace_id: UUID, run_id: UUID | None = None
) -> Subquery:
    """Follow a withdrawn checksum through any subsequent moves and version swaps."""
    prior = select(
        DataSource.checksum.label("digest"), DataSource.replaced_by_id.label("next_id")
    ).where(
        DataSource.workspace_id == workspace_id,
        DataSource.checksum.in_(checksums),
        DataSource.removed_at.is_not(None),
        DataSource.replaced_by_id.is_not(None),
    )
    if run_id is not None:
        prior = prior.where(DataSource.run_id == run_id)
    chain = prior.cte(recursive=True)
    chain = chain.union(
        select(chain.c.digest, DataSource.replaced_by_id)
        .join(DataSource, DataSource.id == chain.c.next_id)
        .where(DataSource.workspace_id == workspace_id, DataSource.replaced_by_id.is_not(None))
    )
    return (
        select(chain.c.digest, DataSource.id.label("source_id"))
        .join(DataSource, DataSource.id == chain.c.next_id)
        .where(
            DataSource.workspace_id == workspace_id,
            DataSource.removed_at.is_(None),
            active_source(),
        )
        .subquery()
    )


def _matching_sources(workspace_id: UUID, checksums: set[str]) -> Select[DataSource]:
    successors = live_successors(checksums, workspace_id=workspace_id)
    return select(DataSource).where(
        DataSource.workspace_id == workspace_id,
        or_(DataSource.checksum.in_(checksums), DataSource.id.in_(select(successors.c.source_id))),
        DataSource.removed_at.is_(None),
    )


def active_source() -> ColumnElement[bool]:
    """A source with no jobs or at least one job that did not fail."""
    has_job = exists().where(IngestionJob.data_source_id == DataSource.id)
    has_live_job = exists().where(
        IngestionJob.data_source_id == DataSource.id,
        ~INGESTION_FAILED.sql(IngestionJob.status),
    )
    return or_(~has_job, has_live_job)


def imported_series(db: Session, row: StagedSourceFile) -> ImportedSeriesRead | None:
    """Allow another split only if every prior source selected one series on the same axes."""
    layout = None
    labels: set[str] = set()
    for source in db.scalars(
        _matching_sources(row.workspace_id, {row.sha256}).where(active_source())
    ):
        if source.parser_version != PARSER_VERSION or source.interpretation_options is None:
            return None
        try:
            profile = parse_profile(source.interpretation_options)
        except LayoutRefusal:
            return None
        if not profile.series:
            return None
        base = profile.model_copy(update={"series": None}).model_dump(mode="json")
        if layout is not None and layout != base:
            return None
        layout = base
        labels.add(profile.series.select)
    return ImportedSeriesRead(layout=layout, labels=sorted(labels)) if layout is not None else None


def ingested_duplicate(db: Session, row: StagedSourceFile) -> IngestedSourceRead | None:
    """Prefer an imported copy to a failed attempt, even if the failure is newer."""
    return _ingested_matches(db, row.workspace_id, {row.sha256}).get(row.sha256)


def _ingested_matches(
    db: Session, workspace_id: UUID, checksums: set[str]
) -> dict[str, IngestedSourceRead]:
    matches = db.execute(
        _matching_sources(workspace_id, checksums)
        .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
        .add_columns(UploadedFile.status)
        .ext(distinct_on(DataSource.checksum))
        .order_by(
            DataSource.checksum,
            (UploadedFile.status == UploadedFileStatus.FAILED).asc().nulls_last(),
            DataSource.ingested_at.desc().nulls_last(),
            DataSource.created_at.desc(),
            DataSource.id.desc(),
        )
    )
    return {
        source.checksum: IngestedSourceRead(
            id=source.id,
            name=source.source_name or source.source_type,
            run_id=source.run_id,
            status=status,
        )
        for source, status in matches
        if source.checksum is not None
    }


def staged_example(db: Session, workspace_id: UUID, digest: str) -> UUID | None:
    """Choose the matching copy that leaves the most time for review."""
    return db.scalar(
        select(StagedSourceFile.id)
        .where(*_listed(db, workspace_id, None), StagedSourceFile.sha256 == digest)
        .order_by(StagedSourceFile.expires_at.desc(), StagedSourceFile.id)
        .limit(1)
    )


def staged_duplicates(
    db: Session, workspace_id: UUID, rows: Sequence[StagedSourceFile]
) -> dict[UUID, StagedDuplicate]:
    """Name each staged file whose bytes a data source holds, or an earlier staged file does."""
    digests = {row.sha256 for row in rows}
    successors = live_successors(digests, workspace_id=workspace_id)
    ingested = set(
        db.scalars(
            select(DataSource.checksum)
            .where(
                DataSource.workspace_id == workspace_id,
                DataSource.checksum.in_(digests),
                DataSource.removed_at.is_(None),
            )
            .union(select(successors.c.digest))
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
            .ext(distinct_on(StagedSourceFile.sha256))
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
            uploaded.id,
            uploaded.filename,
            uploaded.file_size,
            uploaded.file_path,
            None,
            consumed=True,
        )
    return StagedBytes(
        row.id, row.original_name, row.size_bytes, row.file_path, row.reservation_id, consumed=False
    )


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
