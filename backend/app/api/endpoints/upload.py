"""Endpoint for CSV uploads and ingestion into the database."""

import hashlib
import logging
import os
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
from app.models.domain import DataSource, Measurement, MeasurementType, Run, Unit, UploadedFile
from app.models.settings import SystemSetting
from app.schemas.bioprocess import (
    AmbiguousResolution,
    FileUploadResponse,
    ResolutionStatus,
)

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

    # Read file content for checksum and then write to disk
    file_content = file.file.read()
    checksum = hashlib.sha256(file_content).hexdigest()
    file.file.seek(0)

    with open(file_path, "wb") as buffer:
        buffer.write(file_content)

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

    processor = CSVProcessor(db)
    result = processor.process_file(str(file_path))

    if not result['success']:
        try:
            file_path.unlink()
        except OSError as cleanup_err:
            logger.warning(f"Failed to cleanup file {file_path}: {cleanup_err}")
        raise HTTPException(400, f"Failed to process CSV: {result['error']}")

    upload_metadata = dict(result['metadata'])
    upload_metadata['resolution_status'] = result.get('resolution_status', {})
    upload_metadata['timezone'] = effective_timezone

    db_file = UploadedFile(
        filename=safe_name,
        file_size=file_path.stat().st_size,
        status="completed",
        upload_metadata=upload_metadata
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

    codes = sorted({m['variable_name'] for m in result['measurements']})
    symbols = sorted({m['unit'] for m in result['measurements'] if m.get('unit')})

    type_rows = db.query(MeasurementType).filter(MeasurementType.code.in_(codes)).all()
    type_map = {t.code: (t.id, t.default_unit_id) for t in type_rows}

    unit_rows = db.query(Unit).filter(Unit.symbol.in_(symbols)).all()
    unit_map = {u.symbol: u.id for u in unit_rows}

    skipped_measurements = []
    for m in result['measurements']:
        code = m['variable_name']
        mt = type_map.get(code)
        if not mt:
            display = m.get('variable_display_name', code)
            skipped_measurements.append(f"{display} (code: {code})")
            logger.warning(f"Unknown measurement type code during upload: {code}")
            continue
        mt_id, default_unit_id = mt

        symbol = m.get('unit')
        unit_id = unit_map.get(symbol) if symbol else default_unit_id
        if unit_id is None:
            unit_id = default_unit_id

        db.add(Measurement(
            file_id=db_file.id,
            run_id=db_run.id,
            measurement_type_id=mt_id,
            time_hours=float(m['time_hours']),
            ts_utc=m.get('ts_utc'),
            ts_raw=m.get('ts_raw'),
            time_source=m.get('time_source', 'export'),
            timezone=effective_timezone,
            unit_id=unit_id,
            value_numeric=m['value'],
            measurement_metadata={
                'variable_name': m['variable_name'],
                'variable_display_name': m['variable_display_name'],
                'unit_symbol': symbol
            }
        ))

    db.commit()

    time_ranges = {}
    for var_data in result['variables']:
        if var_data['times']:
            time_ranges[var_data['variable_display_name']] = [
                min(var_data['times']),
                max(var_data['times'])
            ]

    resolution_status = _build_resolution_status(result.get('resolution_status', {}))

    skipped_unique = sorted(set(skipped_measurements))
    warnings = []
    if skipped_unique:
        warnings.append(f"Skipped {len(skipped_unique)} unknown measurement types")
    if resolution_status.fallback:
        warnings.append(
            f"Used fallback naming for {len(resolution_status.fallback)} columns"
        )

    return FileUploadResponse(
        file_id=str(db_file.id),
        run_id=str(db_run.id),
        filename=safe_name,
        status="completed",
        rows_processed=result['metadata'].get('total_rows', 0),
        columns_detected=result['metadata'].get('original_columns', []),
        time_ranges=time_ranges,
        resolution_status=resolution_status,
        skipped_measurements=skipped_unique,
        warnings=warnings,
    )
