"""Endpoint for CSV uploads and ingestion into the database."""

import logging
import tempfile
import uuid
from pathlib import Path
from typing import Literal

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

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.upload_commands import queue_plain_upload
from app.api.upload_destination_commands import queue_destination_upload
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
from app.api.upload_sources import get_run_or_404
from app.core.ambr.options import plan_interpretation
from app.core.ambr.refusal import AmbrRefusal
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_technician,
    workspace_not_found,
)
from app.core.commands import require_idempotency_key
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import profiled_interpretation
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.source_interpretation import (
    SourceInterpretation,
    SourceKind,
    current_interpretation,
)
from app.core.timezone import validate_iana_timezone
from app.db.database import get_db
from app.kernel.refusals import CodedError, Refusal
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
AMBR_OPTIONS_MAX_BYTES = 64 * 1024
LAYOUT_PROFILE_EXTENSIONS = (".csv", ".tsv", ".txt")
LAYOUT_PROFILE_MIME_TYPES = ALLOWED_MIME_TYPES | {"text/tab-separated-values"}
LAYOUT_PROFILE_MAX_BYTES = 512 * 1024
_PROFILE_FILE_KINDS = {"timeseries": "timeseries", "samples": "assay"}
UploadFileKind = Literal["timeseries", "assay", "ambr250_station"]


def resolve_upload_path(relative_path: str) -> Path:
    """Resolve a relative upload path to its full filesystem path."""
    legacy_path = Path(relative_path)
    if legacy_path.is_absolute():
        # Historical UploadedFile rows stored absolute paths; new writes are storage-relative.
        return legacy_path
    return resolve_stored_upload_path(relative_path, storage_root=UPLOAD_STORAGE_DIR)


class AmbrInterval(BaseModel):
    """A half-open ``[start, end)`` window of naive times in the declared clock."""

    model_config = ConfigDict(extra="forbid")

    start: str
    end: str


class AmbrUploadOptions(BaseModel):
    """The ``ambr_options`` form field of an ambr250 station upload."""

    model_config = ConfigDict(extra="forbid")

    channels: list[str] | None = None
    interval: AmbrInterval | None = None


def _coded_refusal(exc: CodedError) -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={**exc.context, "code": exc.code, "message": str(exc)},
    )


def _parse_ambr_options(raw: str | None) -> AmbrUploadOptions:
    if raw is None:
        return AmbrUploadOptions()
    if len(raw.encode("utf-8")) > AMBR_OPTIONS_MAX_BYTES:
        raise _coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options is longer than {AMBR_OPTIONS_MAX_BYTES} bytes",
            )
        )
    try:
        return AmbrUploadOptions.model_validate_json(raw)
    except ValidationError as exc:
        raise _coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                "ambr_options must be a JSON object with optional channels (a list of "
                "VariableKeys) and interval ({start, end})",
                {"errors": [error["msg"] for error in exc.errors()]},
            )
        ) from exc


def _parse_layout_profile(raw: str) -> LayoutProfile:
    if len(raw.encode("utf-8")) > LAYOUT_PROFILE_MAX_BYTES:
        raise _coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"layout_profile is longer than {LAYOUT_PROFILE_MAX_BYTES} bytes",
                {"limit": LAYOUT_PROFILE_MAX_BYTES},
            )
        )
    try:
        return parse_profile(raw)
    except LayoutRefusal as exc:
        raise _coded_refusal(exc) from exc


def _ambr_interpretation(
    path: Path, timezone: str | None, options: AmbrUploadOptions
) -> SourceInterpretation:
    try:
        return plan_interpretation(
            path,
            timezone,
            options.channels,
            None if options.interval is None else (options.interval.start, options.interval.end),
        )
    except AmbrRefusal as exc:
        raise _coded_refusal(exc) from exc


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


@router.post(
    "/upload",
    response_model=UploadDestinationAccepted | FileUploadAcceptedResponse | FileUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(_check_upload_destination_visibility),
        Depends(require_workspace_technician),
    ],
)
@limiter.limit(UPLOAD_LIMIT)
def upload_file(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    run_id: str | None = Form(None),
    force_reprocess: bool = Form(False),
    timezone: str | None = Form(None),
    file_kind: UploadFileKind = Form("timeseries"),
    ambr_options: str | None = Form(None),
    layout_profile: str | None = Form(None),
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
    ``.tsv`` or ``.txt`` file.
    ``force_reprocess`` reprocesses an existing matching checksum in the target run.
    """
    is_ambr = file_kind == AMBR_FILE_KIND
    source_kind = "timeseries" if is_ambr else file_kind
    if destination is not None and (run_id is not None or force_reprocess):
        raise HTTPException(422, detail={"code": "upload_destination_requires_new_run"})
    key = require_idempotency_key(idempotency_key)
    if file.filename is None:
        raise HTTPException(400, "Filename is required")
    profile = None if layout_profile is None else _parse_layout_profile(layout_profile)
    if profile is not None and _PROFILE_FILE_KINDS[profile.target] != file_kind:
        raise _coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"a {profile.target} layout_profile applies only to file_kind "
                f"{_PROFILE_FILE_KINDS[profile.target]!r}",
                {"target": profile.target, "file_kind": file_kind},
            )
        )

    ambr_request = None
    if is_ambr:
        ambr_request = _parse_ambr_options(ambr_options)
        if not timezone:
            raise _coded_refusal(
                AmbrRefusal(
                    "ambr_timezone_required",
                    "An ambr250 station import needs a declared timezone",
                )
            )
        if not file.filename.lower().endswith(".zip"):
            raise HTTPException(400, "Only ZIP files are supported for an ambr250 station")
    elif ambr_options is not None:
        raise _coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options applies only to file_kind {AMBR_FILE_KIND!r}",
            )
        )
    elif profile is not None:
        if not file.filename.lower().endswith(LAYOUT_PROFILE_EXTENSIONS):
            raise HTTPException(400, "Only .csv, .tsv and .txt files are read with a profile")
    elif not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only CSV files are supported")

    if file.size is not None and file.size > MAX_FILE_SIZE:
        raise HTTPException(413, detail={"code": "upload_too_large"})

    if is_ambr:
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
    file_id = str(uuid.uuid4())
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
            reservation_id = reserve_retained_upload(
                db.get_bind(),
                workspace_id=workspace_id,
                request_id=uuid.UUID(file_id),
                max_bytes=file.size if file.size is not None else MAX_FILE_SIZE,
                storage_root=UPLOAD_STORAGE_DIR,
            )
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
                interpretation = _ambr_interpretation(
                    temp_file_path, effective_timezone, ambr_request
                )
            elif profile is not None and profile.target == "samples":
                interpretation = samples_interpretation(profile, effective_timezone)
            elif profile is not None:
                interpretation = profiled_interpretation(profile, effective_timezone)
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
            if not published:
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
