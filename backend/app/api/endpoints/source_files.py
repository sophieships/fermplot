"""Staging a source file unparsed, reading the staged files and deleting one."""

import logging
import tempfile
import uuid
from pathlib import Path
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import command_receipt, no_store_route, run_scoped_command
from app.api.endpoints import upload as upload_endpoint
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.api.upload_files import (
    cleanup_upload_file,
    publish_staged_upload,
    stream_upload_to_disk,
    sync_staged_upload,
    upload_checksum,
    upload_file_exclusion,
    validate_mime_type,
    validate_zip_upload,
)
from app.auth import (
    active_workspace,
    apply_receipt_headers,
    assert_live_workspace_authority,
    optional_idempotency_key,
    require_capability_enabled,
    require_idempotency_key,
    require_workspace_technician,
)
from app.core.clock import transaction_time
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile import (
    DELIMITED_EXTENSIONS,
    LAYOUT_WORKBOOK_PROFILE_REQUIRED,
    LayoutRefusal,
    admit_name,
)
from app.core.rate_limit import DATA_LIMIT, STAGE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    CommandReceipt,
    DelegatedCredential,
    StagedSourceFile,
    StagedSourceFileLayout,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.common import DIGEST_PATTERN
from app.schemas.source_files import (
    SOURCE_FILE_PAGE_MAX,
    InboxOrigin,
    SourceFileCount,
    SourceFileDetailRead,
    SourceFilePage,
    SourceFileRead,
    SourceFileReceiptRead,
    SourceFileResultRead,
)
from app.services import upload_storage
from app.services.audit import log_event
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    replay_retry,
)
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    reserve_retained_upload,
    staged_copy_path,
)
from app.services.source_file_inspection import staged_matches
from app.services.staged_source_files import (
    STAGED_FILE_LIFETIME,
    check_inbox_capacity,
    count_staged_files,
    imported_series,
    ingested_duplicate,
    lock_staged_layouts,
    read_staged_files,
    release_staged_file,
    staged_duplicates,
    visible_staged_file,
    with_import_history,
)

logger = logging.getLogger(__name__)
router = APIRouter(route_class=no_store_route("invalid_source_file_request"))

RESULT_KIND = "staged_source_file"
_STAGE_OPERATION = "source_files.stage"
ARCHIVE_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".zip": "application/zip",
}
STAGED_EXTENSIONS = (*DELIMITED_EXTENSIONS, *ARCHIVE_MEDIA_TYPES)

_CODED: dict[str, object] = {"type": "object", "required": ["code"], "properties": {"code": TEXT}}
_INVALID = coded_refusal("invalid_source_file_request")
_NOT_FOUND = refusal_responses(
    404, "No staged source file in the active workspace has this id", coded_refusal("not_found")
)
_REVISION_NOT_FOUND = refusal_responses(
    404, "No profile revision in the active workspace has this id", coded_refusal("not_found")
)
_KEY_REUSED = refusal_responses(
    409, "The key was used for another request", coded_refusal("idempotency_key_mismatch")
)
_STAGE_RESPONSES = {
    **refusal_responses(400, "The multipart body cannot be read", TEXT),
    **refusal_responses(409, "The upload volume cannot hold it, or the key was reused", _CODED),
    **refusal_responses(413, "The file is over the size bound", coded_refusal("upload_too_large")),
    **refusal_responses(415, "The leading bytes are not the format the name says", TEXT),
    **validation_responses(
        _INVALID,
        coded_refusal("source_file_type_unsupported", extensions={"type": "array", "items": TEXT}),
        coded_refusal("layout_workbook_format_unsupported", message=TEXT, extension=TEXT),
    ),
}


def _admitted(file: UploadFile) -> tuple[str, str]:
    """Return the name and media type of a file some upload reads, refusing it otherwise.

    Refused by name, size or leading bytes as the upload route refuses them; an ``.xlsx``
    needs no layout profile until it is promoted.
    """
    name = file.filename
    if name is None or name == "":
        raise HTTPException(400, "Filename is required")
    try:
        admit_name(name, None)
    except LayoutRefusal as exc:
        if exc.code != LAYOUT_WORKBOOK_PROFILE_REQUIRED:
            raise upload_options.coded_refusal(exc) from exc
    suffix = Path(name.lower()).suffix
    if suffix not in STAGED_EXTENSIONS:
        raise Refusal(
            RefusalKind.INVALID, "source_file_type_unsupported", extensions=list(STAGED_EXTENSIONS)
        )
    if file.size is not None and file.size > upload_storage.MAX_FILE_SIZE:
        raise HTTPException(413, detail={"code": "upload_too_large"})
    if suffix in ARCHIVE_MEDIA_TYPES:
        validate_zip_upload(file)
        return name, ARCHIVE_MEDIA_TYPES[suffix]
    return name, validate_mime_type(file, upload_endpoint.LAYOUT_PROFILE_MIME_TYPES)


def _reads(db: Session, workspace_id: UUID, rows: list[StagedSourceFile]) -> list[SourceFileRead]:
    duplicates = staged_duplicates(db, workspace_id, rows)
    reads = [
        SourceFileRead.model_validate(row).model_copy(update={"duplicate": duplicates.get(row.id)})
        for row in rows
    ]
    return with_import_history(db, workspace_id, reads)


def _receipt(
    response: Response, receipt: CommandReceipt, *, replayed: bool, location: str | None = None
) -> SourceFileReceiptRead:
    apply_receipt_headers(response, receipt, replayed=replayed, location=location)
    return command_receipt(
        receipt,
        SourceFileReceiptRead,
        result=SourceFileResultRead.model_validate({"kind": RESULT_KIND, "id": receipt.result_id}),
    )


def _staged_receipt(response: Response, outcome: CommandOutcome) -> SourceFileReceiptRead:
    return _receipt(
        response,
        outcome.receipt,
        replayed=outcome.replayed,
        location=f"/api/source-files/{outcome.receipt.result_id}",
    )


def _inbox_origin(
    actor: Principal, name: str, folder: str | None, watch_path: UUID | None, version: int | None
) -> InboxOrigin | None:
    if actor.delegated is None:
        if any(value is not None for value in (folder, watch_path, version)):
            raise Refusal(RefusalKind.INVALID, "invalid_source_file_request")
        return None
    if (
        folder is None
        or watch_path is None
        or version is None
        or len(name) > 255
        or name.lower().endswith(".zip")
        or any(
            not part.isprintable() or part.strip() in {"", ".", ".."} or "/" in part or "\\" in part
            for part in (name, folder)
        )
    ):
        raise Refusal(RefusalKind.INVALID, "invalid_source_file_request")
    # A path groups versions for review only. It never authorizes a run or a replacement.
    path_id = canonical_digest(
        [str(actor.delegated.workspace_id), str(actor.id), str(watch_path), folder, name],
        ARTIFACT_V1,
    )
    return InboxOrigin(folder=folder, path_id=path_id, version=version)


def _stage_request(
    idempotency_key: str, checksum: str, safe_name: str, origin: InboxOrigin | None
) -> CommandRequest:
    return CommandRequest(
        operation=_STAGE_OPERATION,
        idempotency_key=idempotency_key,
        path={},
        body={
            "checksum": checksum,
            "filename": safe_name,
            **(origin.model_dump() if origin is not None else {}),
        },
    )


@router.post(
    "/source-files",
    response_model=SourceFileReceiptRead,
    operation_id="stage_source_file",
    status_code=201,
    responses=_STAGE_RESPONSES,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(STAGE_LIMIT)
def stage_source_file(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    folder: str | None = Form(None, min_length=1, max_length=255),
    watch_path: UUID | None = Form(None),
    version: int | None = Form(None, ge=1, le=2147483647),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
) -> SourceFileReceiptRead:
    """Store a file some upload reads, unparsed, for a later upload to promote.

    The file counts against the volume's upload reservation until it is promoted, deleted
    or expires, seven days after it is staged.
    """
    original_name, media_type = _admitted(file)
    origin = _inbox_origin(actor, original_name, folder, watch_path, version)
    safe_name = Path(original_name).name
    retried = replay_retry(
        db,
        actor=actor,
        minimum_role="technician",
        capability=None,
        operation=_STAGE_OPERATION,
        idempotency_key=idempotency_key,
        request=lambda: _stage_request(idempotency_key, upload_checksum(file), safe_name, origin),
    )
    if retried is not None:
        return _staged_receipt(response, retried)
    root = upload_storage.resolve_upload_storage_dir()
    workspace_id = active_workspace(actor).id
    staged_id = uuid.uuid4()
    path = staged_copy_path(root, staged_id)
    created: list[Path] = []
    stored: list[Path] = []
    temp_path: Path | None = None
    reservation_id = None
    committed = False
    with upload_file_exclusion(root):
        try:
            reservation_id = reserve_retained_upload(
                db.get_bind(),
                workspace_id=workspace_id,
                request_id=staged_id,
                max_bytes=file.size if file.size is not None else upload_storage.MAX_FILE_SIZE,
                storage_root=root,
            )
            with tempfile.NamedTemporaryFile(
                dir=root, prefix=f"{staged_id}_", suffix=".tmp", delete=False
            ) as buffer:
                temp_path = Path(buffer.name)
                created.append(temp_path)
                checksum = stream_upload_to_disk(
                    file, buffer, max_bytes=upload_storage.MAX_FILE_SIZE
                )
            sync_staged_upload(temp_path)

            def handler(context: CommandContext) -> CommandResult:
                if origin is not None:
                    check_inbox_capacity(db, workspace_id, temp_path.stat().st_size)
                lock_staged_layouts(db, workspace_id, scanning=False)
                created.append(path)
                stored.append(path)
                publish_staged_upload(temp_path, path, root)
                staged = StagedSourceFile(
                    id=staged_id,
                    workspace_id=workspace_id,
                    reservation_id=reservation_id,
                    original_name=original_name,
                    file_path=path.name,
                    size_bytes=path.stat().st_size,
                    sha256=checksum,
                    media_type=media_type,
                    staged_by=context.audit.actor_name,
                    expires_at=transaction_time() + STAGED_FILE_LIFETIME,
                )
                with path.open("rb") as stream:
                    found = staged_matches(db, staged, stream, origin=origin)
                staged.layout_fingerprint = found.layout_fingerprint
                if actor.delegated:
                    # Serialize publication with revocation after reading the potentially slow file.
                    db.query(DelegatedCredential.id).filter_by(
                        id=actor.delegated.credential_id
                    ).with_for_update(read=True).one_or_none()
                    assert_live_workspace_authority(db, actor, "technician")
                    require_capability_enabled("agent_access")
                db.add(staged)
                db.flush()
                db.add_all(
                    StagedSourceFileLayout(
                        staged_source_file_id=staged_id,
                        workspace_id=workspace_id,
                        sheet=table.sheet,
                        layout_fingerprint=table.fingerprint,
                    )
                    for table in found.tables
                )
                log_event(
                    db,
                    ctx=context.audit,
                    action=AuditAction.CREATE,
                    target_type=TargetType.UPLOAD,
                    target_id=str(staged_id),
                    after={"staged": True, **context.request.body},
                    workspace_id=workspace_id,
                    strict=True,
                )
                return CommandResult(201, RESULT_KIND, staged_id, None, None)

            outcome = run_scoped_command(
                request,
                db,
                actor,
                _stage_request(idempotency_key, checksum, safe_name, origin),
                handler=handler,
                check_visibility=lambda: None,
                minimum_role="technician",
                capability=None,
            )
            committed = not outcome.replayed
            return _staged_receipt(response, outcome)
        except RetainedStorageError as exc:
            db.rollback()
            raise HTTPException(409, detail={"code": exc.code}) from exc
        finally:
            cleanup_upload_file(temp_path, workspace_id, str(staged_id), root)
            if not committed:
                for published in stored:
                    cleanup_upload_file(published, workspace_id, str(staged_id), root)
                try:
                    abandon_retained_upload(
                        db.get_bind(),
                        reservation_id,
                        cleaned_paths=tuple(created),
                        storage_root=root,
                    )
                except Exception:  # accounting runs after the refusal and must not replace it
                    logger.warning(
                        "Unstaged source file reservation %s requires reconciliation",
                        reservation_id,
                        exc_info=True,
                    )


@router.get(
    "/source-files",
    response_model=SourceFilePage,
    operation_id="list_source_files",
    responses={
        **_REVISION_NOT_FOUND,
        **validation_responses(_INVALID, coded_refusal("invalid_cursor")),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def list_source_files(
    request: Request,
    limit: int = Query(25, ge=1, le=SOURCE_FILE_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    inbox: bool = Query(False),
    inbox_path: str | None = Query(None, pattern=DIGEST_PATTERN),
    source_profile_revision_id: UUID | None = Query(None),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> SourceFilePage:
    """List this workspace's unexpired staged source files newest first.

    ``source_profile_revision_id`` keeps the files recorded as holding the table that
    revision reads.
    """
    workspace_id = active_workspace(actor).id
    rows, next_cursor = read_staged_files(
        db,
        workspace_id,
        limit=limit,
        cursor=cursor,
        revision_id=source_profile_revision_id,
        inbox=inbox,
        inbox_path=inbox_path,
    )
    return SourceFilePage(items=_reads(db, workspace_id, rows), next_cursor=next_cursor)


@router.get(
    "/source-files/count",
    response_model=SourceFileCount,
    operation_id="count_source_files",
    responses={**_REVISION_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def count_source_files(
    request: Request,
    source_profile_revision_id: UUID = Query(...),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> SourceFileCount:
    """Count the staged source files the listing holds for ``source_profile_revision_id``.

    These are this workspace's unexpired staged files recorded as holding the table that
    revision reads.
    """
    workspace_id = active_workspace(actor).id
    return SourceFileCount(count=count_staged_files(db, workspace_id, source_profile_revision_id))


@router.get(
    "/source-files/{source_file_id}",
    response_model=SourceFileDetailRead,
    operation_id="get_source_file",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def get_source_file(
    request: Request,
    source_file_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> SourceFileDetailRead:
    """Read one unexpired staged source file."""
    workspace_id = active_workspace(actor).id
    row = visible_staged_file(db, workspace_id, source_file_id)
    view = _reads(db, workspace_id, [row])[0]
    return SourceFileDetailRead(
        **view.model_dump(),
        imported_series=imported_series(db, row) if view.duplicate == "ingested" else None,
        ingested_source=ingested_duplicate(db, row) if view.duplicate == "ingested" else None,
    )


@router.delete(
    "/source-files/{source_file_id}",
    response_model=SourceFileReceiptRead,
    operation_id="delete_source_file",
    responses={**_NOT_FOUND, **_KEY_REUSED, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def delete_source_file(
    request: Request,
    response: Response,
    source_file_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
) -> SourceFileReceiptRead:
    """Delete a staged source file and return its charge on the upload volume."""
    workspace_id = active_workspace(actor).id
    removed: list[tuple[str, UUID | None]] = []

    def handler(context: CommandContext) -> CommandResult:
        row = visible_staged_file(db, workspace_id, source_file_id, for_update=True)
        removed.append((row.file_path, row.reservation_id))
        db.delete(row)
        log_event(
            db,
            ctx=context.audit,
            action=AuditAction.DELETE,
            target_type=TargetType.UPLOAD,
            target_id=str(row.id),
            before={"staged": True, "filename": row.original_name, "checksum": row.sha256},
            workspace_id=workspace_id,
            strict=True,
        )
        return CommandResult(200, RESULT_KIND, row.id, None, None)

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="source_files.delete",
            idempotency_key=idempotency_key,
            path={"source_file_id": str(source_file_id)},
            body={},
        ),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="technician",
        capability=None,
    )
    if removed and not outcome.replayed:
        release_staged_file(db.get_bind(), upload_storage.resolve_upload_storage_dir(), *removed[0])
    return _receipt(response, outcome.receipt, replayed=outcome.replayed)
