from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session
import uuid
import shutil
from pathlib import Path
import os
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.models.domain import Measurement, MeasurementType, Unit
from app.schemas.bioprocess import FileUploadResponse
from app.core.csv_processor import CSVProcessor
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

@router.post("/upload", response_model=FileUploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    # Validate file type
    if not file.filename.lower().endswith('.csv'):
        raise HTTPException(400, "Only CSV files are supported")
    
    # Generate unique ID and sanitize filename (strip directories)
    file_id = str(uuid.uuid4())
    safe_name = Path(file.filename).name
    file_path = UPLOAD_DIR / f"{file_id}_{safe_name}"
    
    # Save file
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    
    # Process CSV
    processor = CSVProcessor()
    result = processor.process_file(str(file_path))
    
    if not result['success']:
        raise HTTPException(400, f"Failed to process CSV: {result['error']}")
    
    # Store file metadata
    db_file = UploadedFile(
        id=file_id,
        filename=safe_name,
        file_size=file_path.stat().st_size,
        status="completed",
        file_metadata=result['metadata']
    )
    db.add(db_file)

    # Store individual measurements (legacy table)
    for measurement in result['measurements']:
        db_measurement = BioprocessMeasurement(
            file_id=file_id,
            time_hours=measurement['time_hours'],
            variable_name=measurement['variable_name'],
            variable_display_name=measurement['variable_display_name'],
            value=measurement['value'],
            unit=measurement['unit']
        )
        db.add(db_measurement)

    # Also insert into new combined measurements table (dual-write)
    # 1) Prepare lookup maps for measurement_types and units
    codes = sorted({m['variable_name'] for m in result['measurements']})
    symbols = sorted({m['unit'] for m in result['measurements'] if m.get('unit')})

    type_rows = db.query(MeasurementType).filter(MeasurementType.code.in_(codes)).all()
    type_map = {t.code: (t.id, t.default_unit_id) for t in type_rows}

    unit_rows = db.query(Unit).filter(Unit.symbol.in_(symbols)).all()
    unit_map = {u.symbol: u.id for u in unit_rows}

    # 2) Determine base timestamp for conversion from hours
    base_str = os.getenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00+00:00")
    try:
        # Accept trailing Z
        if base_str.endswith('Z'):
            base_str = base_str[:-1] + '+00:00'
        base_time = datetime.fromisoformat(base_str)
        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=timezone.utc)
    except Exception:
        base_time = datetime.now(timezone.utc)

    # 3) Insert combined measurements
    for m in result['measurements']:
        code = m['variable_name']
        mt = type_map.get(code)
        if not mt:
            # Skip unknown measurement types; alternatively, could create a placeholder
            logger.warning(f"Unknown measurement type code during upload: {code}")
            continue
        mt_id, default_unit_id = mt

        symbol = m.get('unit')
        unit_id = unit_map.get(symbol) if symbol else default_unit_id
        if unit_id is None:
            unit_id = default_unit_id

        # Convert time_hours to timestamp
        hours = float(m['time_hours'])
        ts = base_time + timedelta(hours=hours)

        db.add(Measurement(
            measurement_type_id=mt_id,
            time=ts,
            unit_id=unit_id,
            value_numeric=m['value'],
            metadata_json={
                'file_id': file_id,
                'variable_name': m['variable_name'],
                'variable_display_name': m['variable_display_name'],
                'unit_symbol': symbol
            }
        ))

    db.commit()
    
    # Calculate time ranges for each variable
    time_ranges = {}
    for var_data in result['variables']:
        if var_data['times']:
            time_ranges[var_data['variable_display_name']] = [
                min(var_data['times']),
                max(var_data['times'])
            ]
    
    return FileUploadResponse(
        file_id=file_id,
        filename=safe_name,
        status="completed",
        rows_processed=result['metadata'].get('total_rows', 0),
        columns_detected=result['metadata'].get('original_columns', []),
        time_ranges=time_ranges
    )
