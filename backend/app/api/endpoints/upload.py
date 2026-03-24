"""Endpoint for CSV uploads and ingestion into the database."""

import hashlib
import logging
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone as tz
from pathlib import Path
from typing import BinaryIO

import magic
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.csv_processor import CSVProcessor
from app.core.rate_limit import UPLOAD_LIMIT, limiter
from app.core.timezone import validate_iana_timezone
from app.db.database import get_db
from app.models.domain import DataSource, Run, UploadedFile
from app.models.settings import SystemSetting
from app.schemas.auth import Principal
from app.schemas.bioprocess import (
    AmbiguousResolution,
    FileUploadResponse,
    ResolutionStatus,
)
from app.services.ingestion_pipeline import IngestionPipeline

logger = logging.getLogger(__name__)
router = APIRouter()

BACKEND_DIR = Path(__file__).resolve().parents[3]
DEFAULT_UPLOAD_STORAGE_DIR = BACKEND_DIR / "storage" / "uploads"


def _resolve_upload_storage_dir() -> Path:
    """Resolve the durable upload storage directory from environment."""
    configured_dir = os.getenv("UPLOAD_STORAGE_DIR") or os.getenv("UPLOAD_DIR")
    if not configured_dir:
        return DEFAULT_UPLOAD_STORAGE_DIR

    storage_dir = Path(configured_dir)
    if storage_dir.is_absolute():
        return storage_dir
    return (BACKEND_DIR / storage_dir).resolve()


UPLOAD_STORAGE_DIR = _resolve_upload_storage_dir()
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
    return UPLOAD_STORAGE_DIR / relative_path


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
        col: AmbiguousResolution(
            selected=data['selected'],
            candidates=data['candidates']
        )
        for col, data in raw_status.get('ambiguous', {}).items()
    }
    return ResolutionStatus(
        resolved=raw_status.get('resolved', []),
        auto_created=raw_status.get('auto_created', []),
        ambiguous=ambiguous_map,
        fallback=raw_status.get('fallback', [])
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
    storage_dir = UPLOAD_STORAGE_DIR / data_source_id
    storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir / filename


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


def _resolve_resolution_status(pre_result: dict, db: Session) -> ResolutionStatus:
    """Build response resolution status without reparsing the uploaded file."""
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

    processor = CSVProcessor(db=db, require_db=True)
    resolved_status: dict[str, list[str] | dict[str, dict[str, list[str] | str]]] = {
        'resolved': [],
        'auto_created': [],
        'ambiguous': {},
        'fallback': [],
    }

    for column_name in columns:
        resolved_name, status, candidates = processor._resolve_variable(column_name)
        if status == 'resolved':
            resolved_status['resolved'].append(column_name)
        elif status == 'auto_created':
            resolved_status['auto_created'].append(column_name)
        elif status == 'ambiguous' and candidates:
            ambiguous = resolved_status['ambiguous']
            if isinstance(ambiguous, dict):
                ambiguous[column_name] = {
                    'selected': resolved_name,
                    'candidates': candidates,
                }
        elif status == 'fallback':
            resolved_status['fallback'].append(column_name)

    return _build_resolution_status(resolved_status)


@router.post("/upload", response_model=FileUploadResponse)
@limiter.limit(UPLOAD_LIMIT)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    timezone: str | None = Form(None),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Ingest a CSV file, parse measurements, and persist records.

    Args:
        request: FastAPI request object (used for rate limiting).
        file: CSV file to upload.
        timezone: Optional IANA timezone (e.g., 'America/New_York') for data
            without timezone info. If not provided, uses system default.
        actor: Authenticated principal.
        db: Database session.
    """
    if not file.filename.lower().endswith('.csv'):
        raise HTTPException(400, "Only CSV files are supported")

    if file.size is not None and file.size > MAX_FILE_SIZE:
        max_mb = MAX_FILE_SIZE // (1024 * 1024)
        actual_mb = file.size / (1024 * 1024)
        raise HTTPException(
            413,
            f"File too large: {actual_mb:.1f}MB exceeds {max_mb}MB limit",
        )

    _validate_mime_type(file)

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

        if timezone:
            try:
                validate_iana_timezone(timezone)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        # Resolve timezone: use provided value or fall back to system default
        effective_timezone = timezone
        if not effective_timezone:
            setting = db.query(SystemSetting).filter(
                SystemSetting.key == 'default_timezone'
            ).first()
            effective_timezone = setting.value if setting else 'UTC'
        if not effective_timezone:
            effective_timezone = 'UTC'
        try:
            validate_iana_timezone(effective_timezone)
        except ValueError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Invalid default timezone configured: {effective_timezone}",
            ) from exc

        # Pre-validate CSV before creating DB records or publishing the final path.
        processor = CSVProcessor(db=None, require_db=False)
        pre_result = processor.parse_to_raw(str(temp_file_path))
        if not pre_result["success"]:
            raise HTTPException(
                400,
                f"Failed to process CSV: {pre_result.get('error')}",
            )

        upload_metadata = dict(pre_result["metadata"])
        upload_metadata["timezone"] = effective_timezone

        db_file = UploadedFile(
            filename=safe_name,
            file_size=temp_file_path.stat().st_size,
            status="completed",
            upload_metadata=upload_metadata,
        )
        db.add(db_file)
        db.flush()

        # Create Run record for this upload
        run_name = Path(safe_name).stem
        db_run = Run(
            name=run_name,
            status="completed",
            timezone=effective_timezone,
            run_metadata={"source_file": safe_name},
        )
        db.add(db_run)
        db.flush()

        # Create DataSource linking file to run
        db_data_source = DataSource(
            run_id=db_run.id,
            uploaded_file_id=db_file.id,
            source_type="csv_upload",
            source_name=safe_name,
            checksum=checksum,
            ingested_at=datetime.now(tz.utc),
        )
        db.add(db_data_source)
        db.flush()

        stored_file_path = _build_durable_upload_path(str(db_data_source.id), safe_name)
        shutil.move(str(temp_file_path), str(stored_file_path))
        temp_file_path = None
        db_file.file_path = f"{db_data_source.id}/{safe_name}"
        db_file.file_size = stored_file_path.stat().st_size

        # Run the staged ingestion pipeline
        pipeline = IngestionPipeline(db)
        try:
            job = pipeline.run(
                file_path=str(stored_file_path),
                data_source_id=str(db_data_source.id),
                run_id=str(db_run.id),
                timezone=effective_timezone,
                actor=actor.display_name,
            )
        except Exception as exc:
            raise HTTPException(500, f"Ingestion pipeline failed: {exc}") from exc

        time_ranges = _build_time_ranges(pre_result)
        resolution_status = _resolve_resolution_status(pre_result, db)

        warnings: list[str] = []
        if resolution_status.fallback:
            warnings.append(
                f"Used fallback naming for {len(resolution_status.fallback)} columns"
            )

        response = FileUploadResponse(
            file_id=str(db_file.id),
            run_id=str(db_run.id),
            filename=safe_name,
            status="completed",
            rows_processed=pre_result["metadata"].get("total_rows", 0),
            columns_detected=pre_result["metadata"].get("original_columns", []),
            time_ranges=time_ranges,
            resolution_status=resolution_status,
            skipped_measurements=[],
            warnings=warnings,
            job_id=str(job.id),
        )

        db.commit()
        return response
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("Upload failed for %s", safe_name)
        raise HTTPException(500, f"Upload failed: {exc}") from exc
    finally:
        _cleanup_upload_file(temp_file_path)
