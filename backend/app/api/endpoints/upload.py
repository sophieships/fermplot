"""Endpoint for CSV uploads and ingestion into the database."""

import hashlib
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone as tz
from pathlib import Path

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
from app.schemas.bioprocess import (
    AmbiguousResolution,
    FileUploadResponse,
    ResolutionStatus,
)
from app.services.ingestion_pipeline import IngestionPipeline

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_UPLOAD_DIR = Path(__file__).resolve().parents[3] / "uploads"
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(DEFAULT_UPLOAD_DIR)))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
ALLOWED_MIME_TYPES = {"text/csv", "text/plain", "application/csv"}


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


@router.post("/upload", response_model=FileUploadResponse)
@limiter.limit(UPLOAD_LIMIT)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    timezone: str | None = Form(None),
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Ingest a CSV file, parse measurements, and persist records.

    Args:
        request: FastAPI request object (used for rate limiting).
        file: CSV file to upload.
        timezone: Optional IANA timezone (e.g., 'America/New_York') for data
            without timezone info. If not provided, uses system default.
        actor: Authenticated user/API key identifier.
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
    file_path = UPLOAD_DIR / f"{file_id}_{safe_name}"
    temp_file_path: Path | None = None
    upload_completed = False

    # Read file content for checksum and then write to disk
    file_content = file.file.read()
    checksum = hashlib.sha256(file_content).hexdigest()
    file.file.seek(0)
    try:
        with tempfile.NamedTemporaryFile(
            dir=UPLOAD_DIR,
            prefix=f"{file_id}_",
            suffix=".csv.tmp",
            delete=False,
        ) as buffer:
            buffer.write(file_content)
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

        temp_file_path.replace(file_path)
        temp_file_path = None

        upload_metadata = dict(pre_result["metadata"])
        upload_metadata["timezone"] = effective_timezone

        db_file = UploadedFile(
            filename=safe_name,
            file_size=file_path.stat().st_size,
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

        # Run the staged ingestion pipeline
        pipeline = IngestionPipeline(db)
        try:
            job = pipeline.run(
                file_path=str(file_path),
                data_source_id=str(db_data_source.id),
                run_id=str(db_run.id),
                timezone=effective_timezone,
                actor=actor,
            )
        except Exception as exc:
            raise HTTPException(500, f"Ingestion pipeline failed: {exc}") from exc

        # Re-run process_file for response metadata while still inside the transaction.
        full_processor = CSVProcessor(db)
        full_result = full_processor.process_file(str(file_path))

        time_ranges: dict[str, list[float]] = {}
        for var_data in full_result.get("variables", []):
            if var_data["times"]:
                time_ranges[var_data["variable_display_name"]] = [
                    min(var_data["times"]),
                    max(var_data["times"]),
                ]

        resolution_status = _build_resolution_status(
            full_result.get("resolution_status", {})
        )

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
        upload_completed = True
        return response
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(500, f"Upload failed: {exc}") from exc
    finally:
        if not upload_completed:
            _cleanup_upload_file(temp_file_path)
            _cleanup_upload_file(file_path)
