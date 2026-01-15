"""Endpoint for CSV uploads and ingestion into the database."""

import logging
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.db.database import get_db
from app.models.domain import Measurement, MeasurementType, Unit, UploadedFile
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

@router.post("/upload", response_model=FileUploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Ingest a CSV file, parse measurements, and persist records."""
    if not file.filename.lower().endswith('.csv'):
        raise HTTPException(400, "Only CSV files are supported")

    # Validate file size (50MB limit matches frontend schema)
    MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
    if file.size is not None and file.size > MAX_FILE_SIZE:
        max_mb = MAX_FILE_SIZE // (1024 * 1024)
        actual_mb = file.size / (1024 * 1024)
        raise HTTPException(
            413,
            f"File too large: {actual_mb:.1f}MB exceeds {max_mb}MB limit",
        )

    file_id = str(uuid.uuid4())
    safe_name = Path(file.filename).name
    file_path = UPLOAD_DIR / f"{file_id}_{safe_name}"

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    processor = CSVProcessor(db)
    result = processor.process_file(str(file_path))

    if not result['success']:
        # Clean up orphaned file on processing failure
        try:
            file_path.unlink()
        except OSError as cleanup_err:
            logger.warning(f"Failed to cleanup file {file_path}: {cleanup_err}")
        raise HTTPException(400, f"Failed to process CSV: {result['error']}")

    upload_metadata = dict(result['metadata'])
    upload_metadata['resolution_status'] = result.get('resolution_status', {})

    db_file = UploadedFile(
        filename=safe_name,
        file_size=file_path.stat().st_size,
        status="completed",
        upload_metadata=upload_metadata
    )
    db.add(db_file)
    db.flush()  # Get the generated file ID

    # Dual-write to combined measurements table
    codes = sorted({m['variable_name'] for m in result['measurements']})
    symbols = sorted({m['unit'] for m in result['measurements'] if m.get('unit')})

    type_rows = db.query(MeasurementType).filter(MeasurementType.code.in_(codes)).all()
    type_map = {t.code: (t.id, t.default_unit_id) for t in type_rows}

    unit_rows = db.query(Unit).filter(Unit.symbol.in_(symbols)).all()
    unit_map = {u.symbol: u.id for u in unit_rows}

    base_str = os.getenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00+00:00")
    try:
        # Handle trailing Z in ISO format
        if base_str.endswith('Z'):
            base_str = base_str[:-1] + '+00:00'
        base_time = datetime.fromisoformat(base_str)
        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=timezone.utc)
    except ValueError as e:
        logger.warning(f"Invalid IMPORT_BASE_TIME format '{base_str}': {e}. Using current time.")
        base_time = datetime.now(timezone.utc)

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

        hours = float(m['time_hours'])

        db.add(Measurement(
            file_id=db_file.id,
            measurement_type_id=mt_id,
            time_hours=hours,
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

    # Build resolution status from processor result
    raw_status = result.get('resolution_status', {})
    ambiguous_map = {
        col: AmbiguousResolution(
            selected=data['selected'],
            candidates=data['candidates']
        )
        for col, data in raw_status.get('ambiguous', {}).items()
    }
    resolution_status = ResolutionStatus(
        resolved=raw_status.get('resolved', []),
        auto_created=raw_status.get('auto_created', []),
        ambiguous=ambiguous_map,
        fallback=raw_status.get('fallback', [])
    )

    # Deduplicate skipped measurements (same type may appear multiple times)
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
        filename=safe_name,
        status="completed",
        rows_processed=result['metadata'].get('total_rows', 0),
        columns_detected=result['metadata'].get('original_columns', []),
        time_ranges=time_ranges,
        resolution_status=resolution_status,
        skipped_measurements=skipped_unique,
        warnings=warnings,
    )
