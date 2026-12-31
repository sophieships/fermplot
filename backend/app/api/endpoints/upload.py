import logging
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
from pydantic import ValidationError, WithJsonSchema
from sqlalchemy.orm import Session

from app.api import refusals
from app.api.endpoints.source_file_preview import PREVIEW_UNAVAILABLE
from app.api.refusals import TEXT, refusal_responses, validation_responses
from app.api.upload_commands import PlainUploadResponse, queue_plain_upload, replay_plain_upload
from app.api.upload_destination_commands import (
    queue_destination_upload,
    replay_destination_upload,
)
from app.api.upload_files import (
    StagedUpload,
    StreamedUpload,
    UploadRequest,
    open_staged_source,
    promote_upload,
    upload_checksum,
    validate_mime_type,
    validate_zip_upload,
)
from app.api.upload_options import (
    ASSAY_READER_REFUSALS,
    CONTAINER_MISMATCH,
    LAYOUT_CONFLICT,
    LAYOUT_FIELD_REFUSALS,
    LAYOUT_PROFILE_MAX_BYTES,
    STATION_REFUSALS,
    AmbrOptionsField,
    AssayReaderField,
    SpecifiedSchemaField,
    UploadLayout,
    UploadLimits,
    ambr_interpretation,
    assay_reader_formats,
    check_questions,
    check_review,
    coded_refusal,
    parse_ambr_options,
    parse_assay_reader,
    upload_layout,
)
from app.api.upload_sources import get_run_or_404
from app.auth import (
    active_workspace,
    get_authorization_context,
    require_auth,
    require_idempotency_key,
    require_workspace_technician,
    workspace_not_found,
)
from app.core.ambr.refusal import AmbrRefusal
from app.core.layout_profile import (
    DELIMITED_EXTENSIONS,
    LAYOUT_PROFILE_INVALID,
    LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED,
    LAYOUT_WORKBOOK_PROFILE_REQUIRED,
    WORKBOOK_EXTENSIONS,
    LayoutRefusal,
    admit_name,
)
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import profiled_interpretation
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.record_producers import REACTOR_TERMS
from app.core.source_interpretation import (
    current_interpretation,
)
from app.core.timezone import validate_iana_timezone
from app.db.database import get_db
from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.bioprocess import FileUploadAcceptedResponse, FileUploadResponse
from app.schemas.source_file_split import RUN_NAME_CHARS
from app.schemas.upload_destination import UploadDestination, UploadDestinationAccepted
from app.services import upload_storage
from app.services.audit import resolve_audit_actor_name
from app.services.file_kind_inference import (
    FILE_KIND_SAMPLE_BYTES,
    FileKindInference,
    infer_upload,
)
from app.services.specified_schema import SCHEMA_EXTENSIONS, parse_schema, verify_schema
from app.services.staged_source_files import StagedBytes, staged_bytes
from app.services.upload_destination import check_destination_visibility
from app.workers.ingestion import (
    enqueue_assay_ingestion_job,
    enqueue_audited_reprocess_job,
    enqueue_ingestion_job,
)

logger = logging.getLogger(__name__)
router = APIRouter()

_storage_root = upload_storage.resolve_upload_storage_dir()
try:
    _storage_root.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    raise RuntimeError(f"Cannot create upload storage directory {_storage_root}: {exc}") from exc

ALLOWED_MIME_TYPES = {"text/csv", "text/plain", "application/csv"}
AMBR_FILE_KIND = "ambr250_station"
STATION_EXTENSIONS = (".zip",)
LAYOUT_PROFILE_EXTENSIONS = DELIMITED_EXTENSIONS + WORKBOOK_EXTENSIONS
LAYOUT_PROFILE_MIME_TYPES = ALLOWED_MIME_TYPES | {"text/tab-separated-values"}
_PROFILE_FILE_KINDS = {"timeseries": "timeseries", "samples": "assay"}
UploadFileKind = Literal["timeseries", "assay", "ambr250_station"]


def _resolve_effective_timezone(
    db: Session,
    requested_timezone: str | None,
    run: Run | None = None,
) -> str | None:
    """Validate and return only the timezone explicitly declared for this upload."""
    del db, run
    if requested_timezone is not None:
        try:
            validate_iana_timezone(requested_timezone)
        except ValueError as exc:
            raise Refusal(RefusalKind.INVALID, "upload_timezone_invalid", message=str(exc)) from exc
    return requested_timezone


@router.get("/upload/limits", response_model=UploadLimits)
@limiter.limit(DATA_LIMIT)
def get_upload_limits(
    request: Request,
    actor: Principal = Depends(require_auth),
) -> UploadLimits:
    """Report the size and format the upload route accepts."""
    return UploadLimits(
        max_file_size_bytes=upload_storage.MAX_FILE_SIZE,
        accepted_extensions=[".csv"],
        accepted_media_types=sorted(ALLOWED_MIME_TYPES),
        layout_profile_extensions=list(LAYOUT_PROFILE_EXTENSIONS),
        specified_schema_extensions=list(SCHEMA_EXTENSIONS),
        layout_profile_media_types=sorted(LAYOUT_PROFILE_MIME_TYPES),
        layout_profile_max_bytes=LAYOUT_PROFILE_MAX_BYTES,
        station_extensions=list(STATION_EXTENSIONS),
        assay_readers=assay_reader_formats(),
        reactor_terms=list(REACTOR_TERMS),
    )


@router.post("/upload/file-kind", response_model=FileKindInference)
@limiter.limit(DATA_LIMIT)
def infer_upload_file_kind(
    request: Request,
    file: UploadFile = File(...),
    actor: Principal = Depends(require_auth),
) -> FileKindInference:
    """Report which parser the start of a CSV fits, so the form can preselect it."""
    # The form sends only the first bytes; a character cut at the end never reaches the header.
    data = file.file.read(FILE_KIND_SAMPLE_BYTES)
    return infer_upload(data)


def _parse_upload_destination(destination: str | None = Form(None)) -> UploadDestination | None:
    if destination is None:
        return None
    if len(destination.encode("utf-8")) > 4096:
        raise HTTPException(413, detail={"code": "upload_destination_too_large"})
    try:
        return UploadDestination.model_validate_json(destination)
    except ValidationError as exc:
        raise Refusal(RefusalKind.INVALID, "invalid_upload_destination") from exc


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
        raise Refusal(RefusalKind.INVALID, "upload_source_invalid")
    staged = staged_bytes(db, active_workspace(actor).id, staged_file_id)
    with open_staged_source(upload_storage.resolve_upload_storage_dir(), staged) as handle:
        yield _UploadSource(handle, staged)


@router.post(
    "/upload",
    response_model=UploadDestinationAccepted | FileUploadAcceptedResponse | FileUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        **PREVIEW_UNAVAILABLE,
        **refusal_responses(404, "Not in this workspace", refusals.coded_refusal("not_found")),
        409: {
            "description": "Conflicts with a stored upload, a receipt or a promoted staged "
            "source file, or the command was busy"
        },
        **validation_responses(
            refusals.coded_refusal("upload_source_invalid"),
            refusals.coded_refusal("run_name_invalid"),
            refusals.coded_refusal(LAYOUT_CONFLICT),
            refusals.coded_refusal("specified_schema_invalid"),
            *LAYOUT_FIELD_REFUSALS,
            refusals.coded_refusal(
                LAYOUT_PROFILE_INVALID, message=TEXT, target=TEXT, file_kind=TEXT
            ),
            CONTAINER_MISMATCH,
            refusals.coded_refusal(
                LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED, message=TEXT, extension=TEXT
            ),
            refusals.coded_refusal(LAYOUT_WORKBOOK_PROFILE_REQUIRED, message=TEXT),
            refusals.coded_refusal("upload_csv_extension_unsupported", message=TEXT),
            *ASSAY_READER_REFUSALS,
            *STATION_REFUSALS,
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
    new_run_name: str | None = Form(None, max_length=RUN_NAME_CHARS),
    force_reprocess: bool = Form(False),
    timezone: str | None = Form(None),
    file_kind: UploadFileKind = Form("timeseries"),
    ambr_options: AmbrOptionsField = Form(None),
    layout: UploadLayout = Depends(upload_layout),
    specified_schema: SpecifiedSchemaField = Form(None),
    assay_reader: AssayReaderField = Form(None),
    destination: UploadDestination | None = Depends(_parse_upload_destination),
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> UploadDestinationAccepted | PlainUploadResponse:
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
    A staged time series can use ``specified_schema`` with the reviewed headers, corrections,
    pinned channel rules and preview digest from the specified-schema endpoint.
    ``force_reprocess`` reprocesses an existing matching checksum in the target run.
    ``staged_file_id`` in place of ``file`` promotes a staged source file under the same
    admission, consuming it in the upload's command. A promotion creating a run can
    name it with ``new_run_name``.
    """
    file, staged_source = source
    if new_run_name is not None:
        new_run_name = new_run_name.strip()
        if (
            not new_run_name
            or run_id is not None
            or destination is not None
            or staged_source is None
            or "\x00" in new_run_name
        ):
            raise Refusal(RefusalKind.INVALID, "run_name_invalid")
    is_ambr = file_kind == AMBR_FILE_KIND
    source_kind = "timeseries" if is_ambr else file_kind
    if destination is not None and (run_id is not None or force_reprocess):
        raise Refusal(RefusalKind.INVALID, "upload_destination_requires_new_run")
    if file.filename is None:
        raise HTTPException(400, "Filename is required")
    safe_name = Path(file.filename).name
    profile = layout.profile
    schema = None
    if specified_schema is not None:
        if profile is not None or file_kind != "timeseries" or staged_source is None:
            raise Refusal(RefusalKind.INVALID, LAYOUT_CONFLICT)
        schema, profile = parse_schema(specified_schema)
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
        if timezone is None:
            raise coded_refusal(
                AmbrRefusal(
                    "ambr_timezone_required",
                    "An ambr250 station import needs a declared timezone",
                )
            )
        if not file.filename.lower().endswith(STATION_EXTENSIONS):
            raise coded_refusal(
                AmbrRefusal(
                    "ambr_zip_extension_unsupported",
                    "Only ZIP files are supported for an ambr250 station",
                )
            )
    elif ambr_options is not None:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options applies only to file_kind {AMBR_FILE_KIND!r}",
            )
        )
    elif reader is not None:
        if not file.filename.lower().endswith(reader.extensions):
            raise coded_refusal(
                CodedError(
                    f"Only {' and '.join(reader.extensions)} files are read with this reader",
                    code="assay_reader_extension_unsupported",
                )
            )
    elif profile is None and not file.filename.lower().endswith(".csv"):
        raise coded_refusal(
            CodedError("Only CSV files are supported", code="upload_csv_extension_unsupported")
        )

    if file.size is not None and file.size > upload_storage.MAX_FILE_SIZE:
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
    staged_file_id = None if staged_source is None else staged_source.id
    existing_run = get_run_or_404(db, run_id) if run_id is not None else None
    if existing_run is not None and existing_run.workspace_id != workspace_id:
        raise workspace_not_found()
    target_run_id = None if existing_run is None else existing_run.id
    effective_timezone = _resolve_effective_timezone(db, timezone, existing_run)
    if ambr_request is not None:
        interpretation = ambr_interpretation(file.file, effective_timezone, ambr_request)
    elif profile is not None and profile.target == "samples":
        interpretation = samples_interpretation(profile, effective_timezone)
    elif profile is not None:
        interpretation = profiled_interpretation(profile, effective_timezone)
    elif reader is not None:
        interpretation = reader.interpretation(effective_timezone)
    else:
        interpretation = current_interpretation(file_kind, effective_timezone)

    def sent() -> UploadRequest:
        return UploadRequest(
            safe_name=safe_name,
            checksum=upload_checksum(file),
            interpretation=interpretation,
            file_kind=file_kind,
            staged_file_id=staged_file_id,
            source_profile_revision_id=layout.revision_id,
            new_run_name=new_run_name,
        )

    replayed: UploadDestinationAccepted | PlainUploadResponse | None
    if destination is not None:
        replayed = replay_destination_upload(
            response=response,
            db=db,
            actor=actor,
            destination=destination,
            idempotency_key=key,
            if_match=if_match,
            upload=sent,
        )
    else:
        replayed = replay_plain_upload(
            response=response,
            db=db,
            actor=actor,
            actor_name=actor_name,
            idempotency_key=key,
            run_id=target_run_id,
            force_reprocess=force_reprocess,
            upload=sent,
        )
    if replayed is not None:
        return replayed
    if schema is not None:
        verify_schema(db, actor, schema, staged_source, effective_timezone)
    reviewed = schema is not None or check_review(
        db, actor, staged_source, layout, effective_timezone
    )
    # The worker module reaches this endpoint through the pipeline; handing the queue
    # functions to the command modules keeps them out of that import cycle.
    enqueue = enqueue_assay_ingestion_job if source_kind == "assay" else enqueue_ingestion_job

    def queue(
        streamed: StreamedUpload,
    ) -> tuple[UploadDestinationAccepted | PlainUploadResponse, Path | None]:
        if not reviewed and file_kind in {"timeseries", "assay"}:
            check_questions(streamed.sample, profile, effective_timezone)
        staged = StagedUpload(
            file_id=file_id,
            safe_name=safe_name,
            path=streamed.path,
            checksum=streamed.checksum,
            interpretation=interpretation,
            file_kind=file_kind,
            source_kind=source_kind,
            storage_root=upload_storage.resolve_upload_storage_dir(),
            created_paths=streamed.created_paths,
            staged_file_id=staged_file_id,
            source_profile_revision_id=layout.revision_id,
            new_run_name=new_run_name,
        )
        if destination is not None:
            return queue_destination_upload(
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
        return queue_plain_upload(
            request=request,
            response=response,
            db=db,
            actor=actor,
            actor_name=actor_name,
            idempotency_key=key,
            run_id=target_run_id,
            staged=staged,
            timezone=effective_timezone,
            force_reprocess=force_reprocess,
            enqueue=enqueue,
            enqueue_reprocess=enqueue_audited_reprocess_job,
        )

    return promote_upload(
        db,
        file=file,
        file_id=file_id,
        workspace_id=workspace_id,
        staged_source=staged_source,
        storage_root=upload_storage.resolve_upload_storage_dir(),
        max_bytes=upload_storage.MAX_FILE_SIZE,
        queue=queue,
    )
