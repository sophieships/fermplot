from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session
import uuid
import shutil
from pathlib import Path
import os
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.schemas.bioprocess import FileUploadResponse
from app.core.csv_processor import CSVProcessor
import logging

logger = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/app/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

@router.post("/upload", response_model=FileUploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    # Validate file type
    if not file.filename.endswith(('.csv', '.CSV')):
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
    
    # Store individual measurements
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
        filename=file.filename,
        status="completed",
        rows_processed=result['metadata'].get('total_rows', 0),
        columns_detected=result['metadata'].get('original_columns', []),
        time_ranges=time_ranges
    )
