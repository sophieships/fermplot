"""Upload response bodies for queued work, duplicates and stored parse metadata."""

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.core.ingestion_status import INGESTION_ACTIVE, INGESTION_FAILED, UploadedFileStatus
from app.core.source_interpretation import stored_interpretation
from app.models.domain import (
    DataSource,
    IngestionJob,
    Run,
    SourceProfile,
    SourceProfileRevision,
    UploadedFile,
)
from app.schemas.bioprocess import (
    AmbiguousResolution,
    FileUploadAcceptedResponse,
    FileUploadResponse,
    ResolutionStatus,
    SourceInterpretationResponse,
)
from app.schemas.source_profile_matches import SourceProfileReference, SourceProfileRevisionRef
from app.services.ingestion_failure_messages import safe_failure_message

logger = logging.getLogger(__name__)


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
        resolved_name, resolution, candidates = processor.resolve_variable(column_name)
        if resolution in {"resolved", "auto_created", "fallback", "unresolved"}:
            values = resolved_status[resolution]
            if isinstance(values, list):
                values.append(column_name)
        elif resolution in {"ambiguous", "fuzzy"} and candidates:
            ambiguous = resolved_status["ambiguous"]
            if isinstance(ambiguous, dict):
                ambiguous[column_name] = {
                    "selected": resolved_name,
                    "candidates": candidates,
                }
    return _build_resolution_status(resolved_status)


def uploaded_file_for_source(db: Session, data_source: DataSource) -> UploadedFile | None:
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


def source_profile_reference(db: Session, data_source: DataSource) -> SourceProfileReference | None:
    """Name the profile and revision a source is read under, none for an unprofiled source."""
    if data_source.source_profile_revision_id is None:
        return None
    profile, revision = db.execute(
        select(SourceProfile, SourceProfileRevision)
        .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
        .where(SourceProfileRevision.id == data_source.source_profile_revision_id)
    ).one()
    return SourceProfileReference(
        id=profile.id,
        name=profile.name,
        revision=SourceProfileRevisionRef(id=revision.id, revision_number=revision.revision_number),
    )


def accepted_upload_response(
    *,
    db: Session,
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
        status=str(job.status),
        job_id=str(job.id),
        is_duplicate=is_duplicate,
        interpretation=SourceInterpretationResponse(**stored_interpretation(data_source).as_dict()),
        source_profile=source_profile_reference(db, data_source),
    )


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


def _own_outcome(
    db: Session, data_source: DataSource, uploaded_file: UploadedFile
) -> tuple[str, str | None]:
    """Return a source's status and failure, from its own job when a split shares its upload."""
    shared = db.scalar(
        select(func.count())
        .select_from(DataSource)
        .where(DataSource.uploaded_file_id == uploaded_file.id)
    )
    if not shared or shared < 2:
        return uploaded_file.status, (uploaded_file.upload_metadata or {}).get("ingestion_error")
    job = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.data_source_id == data_source.id)
        .order_by(IngestionJob.created_at.desc())
        .limit(1)
    ).first()
    if job is None:
        return uploaded_file.status, None
    if INGESTION_ACTIVE.holds(job.status):
        return UploadedFileStatus.PROCESSING, None
    if INGESTION_FAILED.holds(job.status):
        detail = job.error_detail if isinstance(job.error_detail, dict) else {}
        code = str(detail.get("code") or "ingestion_failed")
        return UploadedFileStatus.FAILED, safe_failure_message(code, detail)
    return UploadedFileStatus.COMPLETED, None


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

    status, ingestion_error = (
        _own_outcome(db, data_source, uploaded_file)
        if uploaded_file is not None
        else ("completed", None)
    )
    warnings: list[str] = []
    # An ingestion that matched no column leaves the upload row failed; say why here.
    if status == "failed":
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
        status=status,
        rows_processed=rows_processed,
        columns_detected=columns_detected,
        time_ranges=time_ranges,
        resolution_status=resolution_status,
        skipped_measurements=[],
        warnings=warnings,
        job_id=job_id,
        is_duplicate=is_duplicate,
        interpretation=SourceInterpretationResponse(**stored_interpretation(data_source).as_dict()),
        source_profile=source_profile_reference(db, data_source),
    )


def duplicate_upload_response(
    *,
    db: Session,
    data_source: DataSource,
    run: Run,
    checksum: str,
    actor: str,
    fallback_filename: str,
    log_message: str,
) -> FileUploadResponse:
    """Build a response naming the reused source interpretation."""
    existing_file = uploaded_file_for_source(db, data_source)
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
    return payload
