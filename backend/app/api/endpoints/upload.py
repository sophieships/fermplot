"""Endpoint for CSV uploads and ingestion into the database."""

import logging
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal, NamedTuple

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field, ValidationError, WithJsonSchema

from app.api.upload_commands import queue_plain_upload
from app.api.upload_destination_commands import queue_destination_upload
from app.api.upload_options import (
    LAYOUT_PROFILE_MAX_BYTES,
    UploadLayout,
    ambr_interpretation,
    coded_refusal,
    parse_ambr_options,
    parse_assay_reader,
    upload_layout,
)
from app.api.upload_files import (
    StagedUpload,
    cleanup_upload_file,
    finish_upload_accounting,
    stream_upload_to_disk,
    sync_staged_upload,
    upload_file_exclusion,
    validate_mime_type,
    validate_zip_upload,
)
from app.api import refusals
from app.api.refusals import refusal_responses, validation_responses
from app.api.upload_sources import get_run_or_404
from app.core.ambr.refusal import AmbrRefusal
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_technician,
    workspace_not_found,
)
from app.core.commands import require_idempotency_key
from app.core.layout_profile.admission import (
    DELIMITED_EXTENSIONS,
    WORKBOOK_EXTENSIONS,
    admit_name,
)
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import profiled_interpretation
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.source_interpretation import (
    SourceKind,
    current_interpretation,
)
from app.core.timezone import validate_iana_timezone
from app.db.database import get_db
from app.kernel.refusals import NotVisible, Refusal
from app.kernel.wire import IDEMPOTENCY_KEY_HEADER
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.upload_destination import UploadDestination, UploadDestinationAccepted
from app.schemas.bioprocess import FileUploadAcceptedResponse, FileUploadResponse
from app.services.audit import resolve_audit_actor_name
from app.services.file_kind_inference import infer_file_kind
from app.services.retained_storage import (
    RetainedStorageError,
    reserve_retained_upload,
    abandon_retained_upload,
)
from app.services.staged_source_files import StagedBytes, staged_bytes
from app.services.upload_destination import check_destination_visibility
from app.services.upload_storage import (
    resolve_upload_path as resolve_stored_upload_path,
    resolve_upload_storage_dir,
)
from app.workers.ingestion import (
    enqueue_assay_ingestion_job,
    enqueue_ingestion_job,
    enqueue_reprocess_job,
)

logger = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_STORAGE_DIR = resolve_upload_storage_dir()
try:
    UPLOAD_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    raise RuntimeError(
        f"Cannot create upload storage directory {UPLOAD_STORAGE_DIR}: {exc}"
    ) from exc

MAX_FILE_SIZE = 50 * 1024 * 1024
ALLOWED_MIME_TYPES = {"text/csv", "text/plain", "application/csv"}
AMBR_FILE_KIND = "ambr250_station"
LAYOUT_PROFILE_EXTENSIONS = DELIMITED_EXTENSIONS + WORKBOOK_EXTENSIONS
LAYOUT_PROFILE_MIME_TYPES = ALLOWED_MIME_TYPES | {"text/tab-separated-values"}
_PROFILE_FILE_KINDS = {"timeseries": "timeseries", "samples": "assay"}
UploadFileKind = Literal["timeseries", "assay", "ambr250_station"]


def resolve_upload_path(relative_path: str) -> Path:
    """Resolve a relative upload path to its full filesystem path."""
    legacy_path = Path(relative_path)
    if legacy_path.is_absolute():
        # Historical UploadedFile rows stored absolute paths; new writes are storage-relative.
        return legacy_path
    return resolve_stored_upload_path(relative_path, storage_root=UPLOAD_STORAGE_DIR)


def _resolve_effective_timezone(
    db: Session,
    requested_timezone: str | None,
    run: Run | None = None,
) -> str | None:
    """Validate and return only the timezone explicitly declared for this upload."""
    del db, run
    if requested_timezone:
        try:
            validate_iana_timezone(requested_timezone)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return requested_timezone


class UploadLimits(BaseModel):
    """What the upload route will accept, for the form that has to say so up front.

    Filled from the route's own constants: a hint that drifts from the check is worse
    than none.
    """

    max_file_size_bytes: int = Field(..., ge=1)
    accepted_extensions: list[str]
    accepted_media_types: list[str]
    layout_profile_extensions: list[str]
    layout_profile_media_types: list[str]
    layout_profile_max_bytes: int = Field(..., ge=1)


@router.get("/upload/limits", response_model=UploadLimits)
@limiter.limit(DATA_LIMIT)
def get_upload_limits(
    request: Request,
    actor: Principal = Depends(require_auth),
) -> UploadLimits:
    """Report the size and format the upload route accepts."""
    return UploadLimits(
        max_file_size_bytes=MAX_FILE_SIZE,
        accepted_extensions=[".csv"],
        accepted_media_types=sorted(ALLOWED_MIME_TYPES),
        layout_profile_extensions=list(LAYOUT_PROFILE_EXTENSIONS),
        layout_profile_media_types=sorted(LAYOUT_PROFILE_MIME_TYPES),
        layout_profile_max_bytes=LAYOUT_PROFILE_MAX_BYTES,
    )


FILE_KIND_SAMPLE_BYTES = 64 * 1024


class FileKindInference(BaseModel):
    """The file kind a CSV header identifies, or None when the person has to choose."""

    file_kind: SourceKind | None


@router.post("/upload/file-kind", response_model=FileKindInference)
@limiter.limit(DATA_LIMIT)
def infer_upload_file_kind(
    request: Request,
    file: UploadFile = File(...),
    actor: Principal = Depends(require_auth),
) -> FileKindInference:
    """Report which parser the start of a CSV fits, so the form can preselect it."""
    # The form sends only the first bytes; a character cut at the end never reaches the header.
    text = file.file.read(FILE_KIND_SAMPLE_BYTES).decode("utf-8-sig", errors="replace")
    return FileKindInference(file_kind=infer_file_kind(text))


def _parse_upload_destination(destination: str | None = Form(None)) -> UploadDestination | None:
    if destination is None:
        return None
    if len(destination.encode("utf-8")) > 4096:
        raise HTTPException(413, detail={"code": "upload_destination_too_large"})
    try:
        return UploadDestination.model_validate_json(destination)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_upload_destination"}) from exc


def _check_upload_destination_visibility(
    destination: UploadDestination | None = Depends(_parse_upload_destination),
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    if destination is not None:
        check_destination_visibility(db, active_workspace(actor).id, destination)


class _UploadSource(NamedTuple):
    file: UploadFile
    staged: StagedBytes | None


# An absent file part must not turn a present one into a plain field for generated clients.
_FILE_PART = WithJsonSchema({"type": "string", "contentMediaType": "application/octet-stream"})


def _upload_source(
    file: Annotated[UploadFile | None, File(), _FILE_PART] = None,
    staged_file_id: uuid.UUID | None = Form(None),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Iterator[_UploadSource]:
    if file is not None and staged_file_id is None:
        yield _UploadSource(file, None)
        return
    if file is not None or staged_file_id is None:
        raise HTTPException(422, detail={"code": "upload_source_invalid"})
    staged = staged_bytes(db, active_workspace(actor).id, staged_file_id)
    try:
        handle = (UPLOAD_STORAGE_DIR / staged.file_path).open("rb")
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    with handle:
        yield _UploadSource(UploadFile(handle, size=staged.size, filename=staged.name), staged)


@router.post(
    "/upload",
    response_model=UploadDestinationAccepted | FileUploadAcceptedResponse | FileUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        **refusal_responses(404, "Not in this workspace", refusals.coded_refusal("not_found")),
        **refusal_responses(
            409,
            "Conflicts with a stored upload, a receipt or a promoted staged source file",
            {"type": "string"},
            {"type": "object", "required": ["code"], "properties": {"code": {"type": "string"}}},
        ),
        **validation_responses(
            refusals.coded_refusal("upload_source_invalid"),
            refusals.coded_refusal("upload_layout_conflict"),
        ),
    },
    dependencies=[
        Depends(_check_upload_destination_visibility),
        Depends(require_workspace_technician),
    ],
)
@limiter.limit(UPLOAD_LIMIT)
def upload_file(
    request: Request,
    response: Response,
    source: _UploadSource = Depends(_upload_source),
    run_id: str | None = Form(None),
    force_reprocess: bool = Form(False),
    timezone: str | None = Form(None),
    file_kind: UploadFileKind = Form("timeseries"),
    ambr_options: str | None = Form(None),
    layout: UploadLayout = Depends(upload_layout),
    assay_reader: str | None = Form(None),
    destination: UploadDestination | None = Depends(_parse_upload_destination),
    idempotency_key: str | None = Header(None, alias=IDEMPOTENCY_KEY_HEADER),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Upload a source file, deduplicate existing run attachments, and start ingestion.

    ``timezone`` (IANA) applies to naive source timestamps, which are rejected when it is
    omitted. ``file_kind`` selects the parser: ``timeseries`` (default), ``assay``, or
    ``ambr250_station`` for a station ZIP, whose ``ambr_options`` JSON object may name
    ``channels`` (VariableKeys) and an ``interval`` (``{start, end}``). A ``timeseries``
    or ``assay`` upload may carry a grammar 1 ``layout_profile`` JSON document whose
    ``target`` is ``timeseries`` or ``samples`` respectively, which then reads a ``.csv``,
    ``.tsv`` or ``.txt`` file under a delimited container, or an ``.xlsx`` workbook under
    a workbook one. An ``assay`` upload may instead carry an ``assay_reader`` JSON object
    that names an analyser reader and its analyte map, which then reads that analyser's
    export. ``source_profile_revision_id`` in place of ``layout_profile`` reads it under
    an approved revision's layout.
    ``force_reprocess`` reprocesses an existing matching checksum in the target run.
    ``staged_file_id`` in place of ``file`` promotes a staged source file under the same
    admission, consuming it in the upload's command.
    """
    file, staged_source = source
    is_ambr = file_kind == AMBR_FILE_KIND
    source_kind = "timeseries" if is_ambr else file_kind
    if destination is not None and (run_id is not None or force_reprocess):
        raise HTTPException(422, detail={"code": "upload_destination_requires_new_run"})
    key = require_idempotency_key(idempotency_key)
    if file.filename is None:
        raise HTTPException(400, "Filename is required")
    profile = layout.profile
    if profile is not None and _PROFILE_FILE_KINDS[profile.target] != file_kind:
        raise coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"a {profile.target} layout_profile applies only to file_kind "
                f"{_PROFILE_FILE_KINDS[profile.target]!r}",
                {"target": profile.target, "file_kind": file_kind},
            )
        )
    reader = parse_assay_reader(assay_reader, file_kind, profile)
    workbook = False
    if not is_ambr:
        try:
            workbook = admit_name(file.filename, profile)
        except LayoutRefusal as exc:
            raise coded_refusal(exc) from exc

    ambr_request = None
    if is_ambr:
        ambr_request = parse_ambr_options(ambr_options)
        if not timezone:
            raise coded_refusal(
                AmbrRefusal(
                    "ambr_timezone_required",
                    "An ambr250 station import needs a declared timezone",
                )
            )
        if not file.filename.lower().endswith(".zip"):
            raise HTTPException(400, "Only ZIP files are supported for an ambr250 station")
    elif ambr_options is not None:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options applies only to file_kind {AMBR_FILE_KIND!r}",
            )
        )
    elif reader is not None:
        if not file.filename.lower().endswith(reader.extensions):
            raise HTTPException(
                400, f"Only {' and '.join(reader.extensions)} files are read with this reader"
            )
    elif profile is None and not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only CSV files are supported")

    if file.size is not None and file.size > MAX_FILE_SIZE:
        raise HTTPException(413, detail={"code": "upload_too_large"})

    if is_ambr or workbook:
        validate_zip_upload(file)
    else:
        validate_mime_type(
            file, ALLOWED_MIME_TYPES if profile is None else LAYOUT_PROFILE_MIME_TYPES
        )

    try:
        actor_name = resolve_audit_actor_name(actor, context="upload")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Cannot determine upload actor identity: {exc}",
        ) from exc
    workspace_id = active_workspace(actor).id
    file_id = str(uuid.uuid4() if staged_source is None else staged_source.id)
    temp_file_path: Path | None = None
    published = False
    created_paths: list[Path] = []
    reservation_id = None
    existing_run = get_run_or_404(db, run_id) if run_id else None
    if existing_run is not None and existing_run.workspace_id != workspace_id:
        raise workspace_not_found()
    # The worker module reaches this endpoint through the pipeline; handing the queue
    # functions to the command modules keeps them out of that import cycle.
    enqueue = enqueue_assay_ingestion_job if source_kind == "assay" else enqueue_ingestion_job

    with upload_file_exclusion(UPLOAD_STORAGE_DIR):
        try:
            if staged_source is None:
                reservation_id = reserve_retained_upload(
                    db.get_bind(),
                    workspace_id=workspace_id,
                    request_id=uuid.UUID(file_id),
                    max_bytes=file.size if file.size is not None else MAX_FILE_SIZE,
                    storage_root=UPLOAD_STORAGE_DIR,
                )
            else:
                reservation_id = staged_source.reservation_id
            with tempfile.NamedTemporaryFile(
                dir=UPLOAD_STORAGE_DIR,
                prefix=f"{file_id}_",
                suffix=".csv.tmp",
                delete=False,
            ) as buffer:
                temp_file_path = Path(buffer.name)
                created_paths.append(temp_file_path)
                checksum = stream_upload_to_disk(file, buffer, max_bytes=MAX_FILE_SIZE)
            sync_staged_upload(temp_file_path)

            effective_timezone = _resolve_effective_timezone(db, timezone, existing_run)
            if ambr_request is not None:
                interpretation = ambr_interpretation(
                    temp_file_path, effective_timezone, ambr_request
                )
            elif profile is not None and profile.target == "samples":
                interpretation = samples_interpretation(profile, effective_timezone)
            elif profile is not None:
                interpretation = profiled_interpretation(profile, effective_timezone)
            elif reader is not None:
                interpretation = reader.interpretation(effective_timezone)
            else:
                interpretation = current_interpretation(file_kind, effective_timezone)
            staged = StagedUpload(
                file_id=file_id,
                safe_name=Path(file.filename).name,
                path=temp_file_path,
                checksum=checksum,
                interpretation=interpretation,
                file_kind=file_kind,
                source_kind=source_kind,
                storage_root=UPLOAD_STORAGE_DIR,
                created_paths=created_paths,
                staged_file_id=None if staged_source is None else staged_source.id,
                source_profile_revision_id=layout.revision_id,
            )

            if destination is not None:
                payload, stored_file_path = queue_destination_upload(
                    request=request,
                    response=response,
                    db=db,
                    actor=actor,
                    destination=destination,
                    idempotency_key=key,
                    if_match=if_match,
                    staged=staged,
                    enqueue=enqueue,
                )
            else:
                payload, stored_file_path = queue_plain_upload(
                    request=request,
                    response=response,
                    db=db,
                    actor=actor,
                    actor_name=actor_name,
                    idempotency_key=key,
                    run_id=existing_run.id if existing_run is not None else None,
                    staged=staged,
                    timezone=effective_timezone,
                    force_reprocess=force_reprocess,
                    enqueue=enqueue,
                    enqueue_reprocess=enqueue_reprocess_job,
                )
            published = stored_file_path is not None
            if published:
                if staged_source is not None:
                    cleanup_upload_file(
                        UPLOAD_STORAGE_DIR / staged_source.file_path,
                        workspace_id,
                        file_id,
                        UPLOAD_STORAGE_DIR,
                    )
                finish_upload_accounting(db, reservation_id, stored_file_path, UPLOAD_STORAGE_DIR)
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
            cleanup_upload_file(temp_file_path, workspace_id, file_id, UPLOAD_STORAGE_DIR)
            if not published and staged_source is None:
                try:
                    abandon_retained_upload(
                        db.get_bind(),
                        reservation_id,
                        cleaned_paths=tuple(created_paths),
                        storage_root=UPLOAD_STORAGE_DIR,
                    )
                except Exception:  # noqa: BLE001 - accounting runs after the commit and must not fail it
                    logger.warning(
                        "Unpublished upload reservation %s requires reconciliation",
                        reservation_id,
                        exc_info=True,
                    )
