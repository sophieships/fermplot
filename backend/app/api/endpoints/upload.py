"""Endpoint for CSV uploads and ingestion into the database."""

import hashlib
import logging
import shutil
import tempfile
import uuid
from datetime import datetime, timezone as tz
from pathlib import Path
from typing import BinaryIO, Literal

import magic
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field

from app.core.auth import require_auth, workspace_enforcement_enabled
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    workspace_not_found,
)
from app.core.csv_processor import CSVProcessor
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.source_interpretation import (
    SourceInterpretation,
    current_interpretation,
    stored_interpretation,
)
from app.core.timezone import validate_iana_timezone
from app.db.database import get_db
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AuditAction,
    DataSource,
    IngestionJob,
    Run,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.bioprocess import (
    AmbiguousResolution,
    FileUploadAcceptedResponse,
    FileUploadResponse,
    ResolutionStatus,
    SourceInterpretationResponse,
)
from app.services.audit import (
    log_event,
    resolve_audit_actor_name,
    warn_if_audit_not_staged,
)
from app.services.audit_context import AuditContext
from app.services.source_kinds import refuse_assay_reprocess
from app.services.upload_storage import (
    build_durable_upload_path,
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

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
ALLOWED_MIME_TYPES = {"text/csv", "text/plain", "application/csv"}
STREAM_CHUNK_SIZE = 1024 * 1024


def resolve_upload_path(relative_path: str) -> Path:
    """Resolve a relative upload path to its full filesystem path."""
    legacy_path = Path(relative_path)
    if legacy_path.is_absolute():
        # Historical UploadedFile rows stored absolute durable paths. New
        # writes remain storage-relative and use the traversal-safe helper.
        return legacy_path
    return resolve_stored_upload_path(relative_path, storage_root=UPLOAD_STORAGE_DIR)


def _validate_mime_type(file: UploadFile) -> None:
    """Validate file MIME type using libmagic."""
    header = file.file.read(2048)
    file.file.seek(0)

    detected_mime = magic.from_buffer(header, mime=True)
    if detected_mime not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported media type: {detected_mime}. Expected CSV file.",
        )


def _build_resolution_status(raw_status: dict) -> ResolutionStatus:
    """Build ResolutionStatus from processor result."""
    ambiguous_map = {
        col: AmbiguousResolution(selected=data["selected"], candidates=data["candidates"])
        for col, data in raw_status.get("ambiguous", {}).items()
    }
    return ResolutionStatus(
        resolved=raw_status.get("resolved", []),
        auto_created=raw_status.get("auto_created", []),
        ambiguous=ambiguous_map,
        fallback=raw_status.get("fallback", []),
        unresolved=raw_status.get("unresolved", []),
    )


def _cleanup_upload_file(path: Path | None) -> None:
    """Best-effort unlink for temporary or failed upload files."""
    if path is None:
        return

    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Failed to cleanup file %s: %s", path, exc)


def _build_durable_upload_path(data_source_id: str, filename: str) -> Path:
    """Build the durable per-data-source storage path for an uploaded file."""
    return build_durable_upload_path(
        data_source_id,
        filename,
        storage_root=UPLOAD_STORAGE_DIR,
    )


class _HashingWriter:
    """Write-through file wrapper that updates a hash as bytes stream to disk."""

    def __init__(self, destination: BinaryIO, hasher: "hashlib._Hash"):
        self._destination = destination
        self._hasher = hasher

    def write(self, chunk: bytes) -> int:
        self._hasher.update(chunk)
        return self._destination.write(chunk)

    def flush(self) -> None:
        self._destination.flush()


def _stream_upload_to_disk(file: UploadFile, destination: BinaryIO) -> str:
    """Stream an uploaded file to disk while computing a SHA-256 checksum."""
    hasher = hashlib.sha256()
    file.file.seek(0)
    shutil.copyfileobj(
        file.file,
        _HashingWriter(destination, hasher),
        length=STREAM_CHUNK_SIZE,
    )
    destination.flush()
    file.file.seek(0)
    return hasher.hexdigest()


def _build_time_ranges(pre_result: dict) -> dict[str, list[float]]:
    """Build response time ranges from parse_to_raw metadata."""
    metadata = pre_result.get("metadata", {})
    time_ranges: dict[str, list[float]] = {}

    variables = metadata.get("variables", [])
    if variables:
        for variable in variables:
            column_name = variable.get("column_name")
            time_range = variable.get("time_range")
            if column_name and time_range:
                time_ranges[column_name] = [time_range[0], time_range[1]]
        return time_ranges

    for record in pre_result.get("raw_records", []):
        column_name = record.get("column_name")
        time_hours = record.get("time_hours")
        if column_name is None or time_hours is None:
            continue

        if column_name not in time_ranges:
            time_ranges[column_name] = [time_hours, time_hours]
        else:
            time_ranges[column_name][0] = min(time_ranges[column_name][0], time_hours)
            time_ranges[column_name][1] = max(time_ranges[column_name][1], time_hours)

    return time_ranges


def _find_duplicate_datasource(
    db: Session,
    run_id: str,
    checksum: str,
    interpretation_fingerprint: str,
) -> DataSource | None:
    """Return a source with identical bytes and interpretation in the target run."""
    query = db.query(DataSource)
    if workspace_enforcement_enabled():
        query = query.join(Run, DataSource.run_id == Run.id).filter(
            DataSource.workspace_id == Run.workspace_id
        )
    return query.filter(
        DataSource.run_id == run_id,
        DataSource.checksum == checksum,
        DataSource.interpretation_fingerprint == interpretation_fingerprint,
    ).first()


def _get_run_or_404(db: Session, run_id: str) -> Run:
    """Fetch a run by ID or raise 404."""
    try:
        run_uuid = uuid.UUID(run_id)
    except ValueError as exc:
        if workspace_enforcement_enabled():
            raise workspace_not_found(f"Run {run_id} not found") from exc
        raise HTTPException(404, f"Run {run_id} not found") from exc

    run = db.query(Run).filter(Run.id == run_uuid).first()
    if run is None:
        if workspace_enforcement_enabled():
            raise workspace_not_found(f"Run {run_id} not found")
        raise HTTPException(404, f"Run {run_id} not found")
    return run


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


def _resolve_resolution_status(pre_result: dict, db: Session) -> ResolutionStatus:
    """Build response resolution status from stored parse metadata."""
    raw_status = pre_result.get("metadata", {}).get("resolution_status")
    if isinstance(raw_status, dict):
        return _build_resolution_status(raw_status)

    columns = [
        variable["column_name"]
        for variable in pre_result.get("metadata", {}).get("variables", [])
        if variable.get("column_name")
    ]
    if not columns:
        columns = list(
            dict.fromkeys(
                record["column_name"]
                for record in pre_result.get("raw_records", [])
                if record.get("column_name")
            )
        )
    processor = CSVProcessor(db=db, require_db=True, allow_metric_creation=False)
    resolved_status: dict[str, list[str] | dict[str, dict[str, list[str] | str]]] = {
        "resolved": [],
        "auto_created": [],
        "ambiguous": {},
        "fallback": [],
        "unresolved": [],
    }
    for column_name in columns:
        resolved_name, resolution, candidates = processor._resolve_variable(column_name)
        if resolution in {"resolved", "auto_created", "fallback", "unresolved"}:
            values = resolved_status[resolution]
            if isinstance(values, list):
                values.append(column_name)
        elif resolution == "ambiguous" and candidates:
            ambiguous = resolved_status["ambiguous"]
            if isinstance(ambiguous, dict):
                ambiguous[column_name] = {
                    "selected": resolved_name,
                    "candidates": candidates,
                }
    return _build_resolution_status(resolved_status)


def _create_run_and_datasource(
    db: Session,
    *,
    safe_name: str,
    interpretation: SourceInterpretation,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
) -> tuple[Run, DataSource]:
    """Create a new run and attached data source for an uploaded file."""
    run_name = Path(safe_name).stem
    db_run = Run(
        workspace_id=workspace_id,
        name=run_name,
        status="draft",
        timezone=interpretation.timezone,
        run_metadata={"source_file": safe_name},
    )
    db.add(db_run)
    db.flush()

    db_data_source = DataSource(
        workspace_id=workspace_id,
        run_id=db_run.id,
        uploaded_file_id=uploaded_file.id,
        source_type="csv_upload",
        source_kind=source_kind,
        interpretation_timezone=interpretation.timezone,
        timestamp_policy=interpretation.timestamp_policy,
        parser_version=interpretation.parser_version,
        source_name=safe_name,
        checksum=checksum,
        ingested_at=datetime.now(tz.utc),
    )
    db.add(db_data_source)
    db.flush()

    return db_run, db_data_source


def _attach_to_existing_run(
    db: Session,
    *,
    run: Run,
    safe_name: str,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
    interpretation: SourceInterpretation,
) -> DataSource:
    """Create a new data source attached to an existing run."""
    db_data_source = DataSource(
        workspace_id=workspace_id,
        run_id=run.id,
        uploaded_file_id=uploaded_file.id,
        source_type="csv_upload",
        source_kind=source_kind,
        interpretation_timezone=interpretation.timezone,
        timestamp_policy=interpretation.timestamp_policy,
        parser_version=interpretation.parser_version,
        source_name=safe_name,
        checksum=checksum,
        ingested_at=datetime.now(tz.utc),
    )
    db.add(db_data_source)
    db.flush()
    return db_data_source


def _is_duplicate_checksum_integrity_error(exc: IntegrityError) -> bool:
    """Return whether an error came from interpretation-aware duplicate identity."""
    constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint_name is not None:
        return constraint_name == "ix_data_sources_run_checksum_interpretation"
    return "ix_data_sources_run_checksum_interpretation" in str(exc)


def _build_duplicate_upload_response(
    *,
    response: Response,
    db: Session,
    data_source: DataSource,
    run: Run,
    checksum: str,
    actor: str,
    fallback_filename: str,
    log_message: str,
) -> FileUploadResponse:
    """Build and commit a response naming the reused source interpretation."""
    existing_file = _get_uploaded_file_for_data_source(db, data_source)
    payload = _build_upload_response(
        data_source=data_source,
        run=run,
        uploaded_file=existing_file,
        db=db,
        fallback_filename=fallback_filename,
        data_revision=run.data_revision,
        is_duplicate=True,
    )

    logger.info(
        log_message,
        run.id,
        data_source.id,
        checksum,
        actor,
    )
    response.status_code = status.HTTP_200_OK
    db.commit()
    return payload


def _active_ingestion_job(db: Session, data_source_id: uuid.UUID) -> IngestionJob | None:
    """Return the durable active generation for one source, if it has one."""
    return (
        db.query(IngestionJob)
        .filter(
            IngestionJob.data_source_id == data_source_id,
            IngestionJob.status.in_(("pending", "running")),
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .first()
    )


def _accepted_upload_response(
    *,
    data_source: DataSource,
    run: Run,
    uploaded_file: UploadedFile | None,
    job: IngestionJob,
    fallback_filename: str,
    is_duplicate: bool = False,
) -> FileUploadAcceptedResponse:
    """Build the truthful resource identity for queued or running work."""
    return FileUploadAcceptedResponse(
        file_id=str(uploaded_file.id) if uploaded_file and uploaded_file.id else None,
        data_source_id=str(data_source.id),
        run_id=str(run.id),
        filename=uploaded_file.filename if uploaded_file else fallback_filename,
        status=str(getattr(job, "status")),
        job_id=str(getattr(job, "id")),
        is_duplicate=is_duplicate,
        interpretation=SourceInterpretationResponse(
            **stored_interpretation(data_source).as_dict()
        ),
    )


def _get_uploaded_file_for_data_source(
    db: Session,
    data_source: DataSource,
) -> UploadedFile | None:
    """Fetch the uploaded file associated with a data source when present."""
    if data_source.uploaded_file_id is None:
        return None
    uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
    if uploaded_file is None:
        logger.warning(
            "Data source %s references uploaded_file_id %s but no record found",
            data_source.id,
            data_source.uploaded_file_id,
        )
    return uploaded_file


def _load_response_data(
    uploaded_file: UploadedFile | None,
    pre_result: dict | None,
    db: Session,
) -> tuple[int, list[str], dict[str, list[float]], ResolutionStatus]:
    """Build response fields from fresh parse results or stored upload metadata."""
    if pre_result is not None:
        return (
            pre_result["metadata"].get("total_rows", 0),
            pre_result["metadata"].get("original_columns", []),
            _build_time_ranges(pre_result),
            _resolve_resolution_status(pre_result, db),
        )

    upload_metadata = dict(uploaded_file.upload_metadata or {}) if uploaded_file else {}
    metadata_result = {"metadata": upload_metadata, "raw_records": []}
    raw_status = upload_metadata.get("resolution_status")

    if isinstance(raw_status, dict):
        resolution_status = _build_resolution_status(raw_status)
    else:
        resolution_status = _resolve_resolution_status(metadata_result, db)

    time_ranges = upload_metadata.get("time_ranges")
    if not isinstance(time_ranges, dict):
        time_ranges = _build_time_ranges(metadata_result)

    total_rows = upload_metadata.get("total_rows")
    if not isinstance(total_rows, int):
        total_rows = 0

    original_columns = upload_metadata.get("original_columns")
    if not isinstance(original_columns, list):
        original_columns = []

    return (total_rows, original_columns, time_ranges, resolution_status)


def _build_upload_response(
    *,
    data_source: DataSource,
    run: Run,
    uploaded_file: UploadedFile | None,
    db: Session,
    fallback_filename: str,
    data_revision: int,
    pre_result: dict | None = None,
    job_id: str | None = None,
    is_duplicate: bool = False,
) -> FileUploadResponse:
    """Build the upload response for new uploads or duplicate short-circuits."""
    rows_processed, columns_detected, time_ranges, resolution_status = _load_response_data(
        uploaded_file, pre_result, db
    )

    warnings: list[str] = []
    # An ingestion that matched no column leaves the upload row failed; the
    # caller has to see why here, not only on the run page.
    if uploaded_file is not None and uploaded_file.status == "failed":
        ingestion_error = (uploaded_file.upload_metadata or {}).get("ingestion_error")
        warnings.append(
            str(ingestion_error)
            if ingestion_error
            else "Ingestion produced no measurements for this upload"
        )
    if resolution_status.fallback:
        warnings.append(f"Used fallback naming for {len(resolution_status.fallback)} columns")
    if resolution_status.unresolved:
        warnings.append(
            f"Left {len(resolution_status.unresolved)} columns unresolved for mapping review"
        )

    return FileUploadResponse(
        file_id=str(uploaded_file.id) if uploaded_file and uploaded_file.id else None,
        data_source_id=str(data_source.id),
        run_id=str(run.id),
        data_revision=data_revision,
        filename=uploaded_file.filename if uploaded_file else fallback_filename,
        status=uploaded_file.status if uploaded_file else "completed",
        rows_processed=rows_processed,
        columns_detected=columns_detected,
        time_ranges=time_ranges,
        resolution_status=resolution_status,
        skipped_measurements=[],
        warnings=warnings,
        job_id=job_id,
        is_duplicate=is_duplicate,
        interpretation=SourceInterpretationResponse(
            **stored_interpretation(data_source).as_dict()
        ),
    )


class UploadLimits(BaseModel):
    """What the upload route will accept, for the form that has to say so up front.

    The values are the route's own constants rather than a second copy: a hint that
    drifts from the check is worse than no hint, because it promises an upload that then
    fails after the file has been sent.
    """

    max_file_size_bytes: int = Field(..., ge=1)
    accepted_extensions: list[str]
    accepted_media_types: list[str]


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
    )


@router.post(
    "/upload",
    response_model=FileUploadAcceptedResponse | FileUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(UPLOAD_LIMIT)
def upload_file(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    run_id: str | None = Form(None),
    force_reprocess: bool = Form(False),
    timezone: str | None = Form(None),
    file_kind: Literal["timeseries", "assay"] = Form("timeseries"),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Upload a CSV file, deduplicate existing run attachments, and start ingestion.

    Args:
        request: FastAPI request object (used for rate limiting).
        response: FastAPI response object for status-code overrides.
        file: CSV file to upload.
        run_id: Optional existing run ID to attach this upload to.
        force_reprocess: Reprocess an existing matching checksum in the target run.
        timezone: Optional declared IANA timezone (e.g., 'America/New_York') for
            naive source timestamps. Naive timestamps are rejected when omitted.
        file_kind: Selects the ingestion path; ``timeseries`` (default) parses a
            continuous export, ``assay`` parses a one-row-per-sample-x-analyte file.
        actor: Authenticated principal.
        db: Database session.
    """
    if file.filename is None:
        raise HTTPException(400, "Filename is required")

    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only CSV files are supported")

    if file.size is not None and file.size > MAX_FILE_SIZE:
        max_mb = MAX_FILE_SIZE // (1024 * 1024)
        actual_mb = file.size / (1024 * 1024)
        raise HTTPException(
            413,
            f"File too large: {actual_mb:.1f}MB exceeds {max_mb}MB limit",
        )

    _validate_mime_type(file)

    try:
        actor_name = resolve_audit_actor_name(actor, context="upload")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Cannot determine upload actor identity: {exc}",
        ) from exc
    ctx = AuditContext.from_request(request, actor)
    enforcement_enabled = workspace_enforcement_enabled()
    workspace_id = active_workspace(actor).id if enforcement_enabled else None
    file_id = str(uuid.uuid4())
    safe_name = Path(file.filename).name
    temp_file_path: Path | None = None
    stored_file_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=UPLOAD_STORAGE_DIR,
            prefix=f"{file_id}_",
            suffix=".csv.tmp",
            delete=False,
        ) as buffer:
            checksum = _stream_upload_to_disk(file, buffer)
            temp_file_path = Path(buffer.name)

        existing_run = _get_run_or_404(db, run_id) if run_id else None
        if (
            enforcement_enabled
            and workspace_id is not None
            and existing_run is not None
            and existing_run.workspace_id != workspace_id
        ):
            raise workspace_not_found(f"Run {run_id} not found")
        if existing_run is not None and not enforcement_enabled:
            workspace_id = existing_run.workspace_id
        if workspace_id is None:
            workspace_id = LEGACY_QUARANTINE_ID
        existing_run_id = str(existing_run.id) if existing_run is not None else None
        effective_timezone = _resolve_effective_timezone(db, timezone, existing_run)
        interpretation = current_interpretation(file_kind, effective_timezone)
        if (
            existing_run is not None
            and existing_run.timezone is None
            and interpretation.timezone is not None
        ):
            existing_run.timezone = interpretation.timezone

        existing_duplicate = None
        if existing_run is not None:
            existing_duplicate = _find_duplicate_datasource(
                db,
                str(existing_run.id),
                checksum,
                interpretation.fingerprint,
            )

        if existing_duplicate is not None and not force_reprocess:
            active_job = _active_ingestion_job(db, existing_duplicate.id)
            if active_job is not None:
                existing_file = _get_uploaded_file_for_data_source(db, existing_duplicate)
                db.commit()
                return _accepted_upload_response(
                    data_source=existing_duplicate,
                    run=existing_run,
                    uploaded_file=existing_file,
                    job=active_job,
                    fallback_filename=safe_name,
                    is_duplicate=True,
                )
            return _build_duplicate_upload_response(
                response=response,
                db=db,
                data_source=existing_duplicate,
                run=existing_run,
                checksum=checksum,
                actor=actor_name,
                fallback_filename=safe_name,
                log_message=(
                    "Skipping duplicate upload for run %s; "
                    "reusing data source %s for checksum %s (actor=%s)"
                ),
            )

        if existing_duplicate is not None and force_reprocess:
            # Before any job or upload state: a forced duplicate reprocesses the
            # existing source, and reprocess cannot run an assay source (#644).
            refuse_assay_reprocess(existing_duplicate)
            existing_file = _get_uploaded_file_for_data_source(db, existing_duplicate)
            logger.info(
                "Force reprocessing duplicate upload for run %s; "
                "reusing data source %s for checksum %s (actor=%s)",
                existing_run.id,
                existing_duplicate.id,
                checksum,
                actor,
            )
            active_job = _active_ingestion_job(db, existing_duplicate.id)
            try:
                if active_job is not None:
                    job = active_job
                else:
                    job = enqueue_reprocess_job(
                        db,
                        data_source_id=str(existing_duplicate.id),
                        actor=actor_name,
                        workspace_id=workspace_id,
                    )
                response.status_code = status.HTTP_202_ACCEPTED
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                active_job = _active_ingestion_job(db, existing_duplicate.id)
                if active_job is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Cannot queue reprocessing due to an integrity conflict",
                    ) from exc
                job = active_job
                response.status_code = status.HTTP_202_ACCEPTED
            return _accepted_upload_response(
                data_source=existing_duplicate,
                run=existing_run,
                uploaded_file=existing_file,
                job=job,
                fallback_filename=safe_name,
                is_duplicate=True,
            )

        db_file = UploadedFile(
            workspace_id=workspace_id,
            filename=safe_name,
            file_size=temp_file_path.stat().st_size,
            status="processing",
            upload_metadata={
                "file_kind": file_kind,
                "timezone": effective_timezone,
                "interpretation": interpretation.as_dict(),
            },
        )
        db.add(db_file)
        db.flush()

        if existing_run is None:
            db_run, db_data_source = _create_run_and_datasource(
                db,
                safe_name=safe_name,
                interpretation=interpretation,
                uploaded_file=db_file,
                checksum=checksum,
                workspace_id=workspace_id,
                source_kind=file_kind,
            )
        else:
            db_run = existing_run
            try:
                db_data_source = _attach_to_existing_run(
                    db,
                    run=db_run,
                    safe_name=safe_name,
                    uploaded_file=db_file,
                    checksum=checksum,
                    workspace_id=workspace_id,
                    source_kind=file_kind,
                    interpretation=interpretation,
                )
            except IntegrityError as exc:
                if not _is_duplicate_checksum_integrity_error(exc):
                    raise

                db.rollback()
                if existing_run_id is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Concurrent duplicate race condition unresolved",
                    ) from exc

                db_run = _get_run_or_404(db, existing_run_id)
                if (
                    enforcement_enabled
                    and workspace_id is not None
                    and db_run.workspace_id != workspace_id
                ):
                    raise workspace_not_found(f"Run {existing_run_id} not found")
                existing_duplicate = _find_duplicate_datasource(
                    db,
                    existing_run_id,
                    checksum,
                    interpretation.fingerprint,
                )
                if existing_duplicate is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Upload conflicted with a concurrent duplicate, but no existing "
                        "data source could be resolved.",
                    ) from exc

                return _build_duplicate_upload_response(
                    response=response,
                    db=db,
                    data_source=existing_duplicate,
                    run=db_run,
                    checksum=checksum,
                    actor=actor_name,
                    fallback_filename=safe_name,
                    log_message=(
                        "Resolved concurrent duplicate upload for run %s; "
                        "reusing data source %s for checksum %s (actor=%s)"
                    ),
                )

        stored_file_path = _build_durable_upload_path(str(db_data_source.id), safe_name)
        shutil.move(str(temp_file_path), str(stored_file_path))
        temp_file_path = None
        db_file.file_path = f"{db_data_source.id}/{safe_name}"
        db_file.file_size = stored_file_path.stat().st_size

        enqueue_job = enqueue_assay_ingestion_job if file_kind == "assay" else enqueue_ingestion_job
        try:
            job = enqueue_job(
                db,
                file_path=str(stored_file_path),
                data_source_id=str(db_data_source.id),
                run_id=str(db_run.id),
                timezone_name=effective_timezone,
                actor=actor_name,
                workspace_id=workspace_id,
            )
        except Exception as exc:
            logger.exception(
                "Ingestion queue creation failed for data source %s",
                db_data_source.id,
            )
            raise HTTPException(500, f"Ingestion queue creation failed: {exc}") from exc

        if existing_run is None:
            run_audit_written = log_event(
                db,
                ctx=ctx,
                action=AuditAction.CREATE,
                target_type=TargetType.RUN,
                target_id=str(db_run.id),
                after={
                    "name": db_run.name,
                    "status": db_run.status,
                    "timezone": db_run.timezone,
                    "source_file": safe_name,
                },
                workspace_id=workspace_id,
            )
            warn_if_audit_not_staged(
                run_audit_written,
                action=AuditAction.CREATE,
                target_type=TargetType.RUN,
                target_id=str(db_run.id),
                operation="upload",
                details={
                    "filename": safe_name,
                    "upload_id": str(db_file.id),
                    "data_source_id": str(db_data_source.id),
                },
            )

        upload_audit_written = log_event(
            db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id=str(db_file.id),
            after={
                "filename": db_file.filename,
                "data_source_id": str(db_data_source.id),
                "run_id": str(db_run.id),
                "checksum": checksum,
                "job_id": str(job.id),
            },
            workspace_id=workspace_id,
        )
        warn_if_audit_not_staged(
            upload_audit_written,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id=str(db_file.id),
            operation="upload",
            details={
                "filename": safe_name,
                "run_id": str(db_run.id),
                "data_source_id": str(db_data_source.id),
            },
        )
        response_payload = _accepted_upload_response(
            data_source=db_data_source,
            run=db_run,
            uploaded_file=db_file,
            fallback_filename=safe_name,
            job=job,
        )
        db.commit()
        return response_payload
    except HTTPException:
        db.rollback()
        _cleanup_upload_file(stored_file_path)
        raise
    except Exception as exc:
        db.rollback()
        _cleanup_upload_file(stored_file_path)
        logger.exception("Upload failed for %s", safe_name)
        logger.exception("Upload failed for file %s", file.filename)
        raise HTTPException(500, "Upload failed") from exc
    finally:
        _cleanup_upload_file(temp_file_path)
