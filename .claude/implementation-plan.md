# FermPlot MVP Implementation Plan - Complete Guide (UPDATED)

## For Claude Code/New Developer: Initial Setup
When you receive this plan, follow these steps EXACTLY:
1. Move this entire plan to `.claude/implementation-plan.md`
2. Update `.claude/TODO.md` with the Phase 0-5 task list
3. **COMMIT THESE CHANGES AS YOUR FIRST COMMIT**
4. Start with Phase 0 implementation
5. Follow the git workflow and commit structure exactly as specified

## Phase 0: Documentation Cleanup & Repository Restructuring

### Git Branch & Workflow
```bash
# Create feature branch
git checkout -b feat/repo-restructure

# FIRST COMMIT: Save the implementation plan and updated TODO
git add .claude/implementation-plan.md .claude/TODO.md
git commit -m "docs: add MVP implementation plan and update TODO"

# Then continue with other Phase 0 tasks
```

### 0.1 Archive Outdated Documentation
**Files to Move to `.archive/` directory:**
```bash
mkdir -p .archive/frontend-docs
mv .claude/frontend_guidelines.md .archive/frontend-docs/
mv .claude/frontend_guidelines_adherence_plan.md .archive/frontend-docs/
mv .claude/frontend_implementation_plan.md .archive/frontend-docs/
mv docs/api-layer-guide.md .archive/frontend-docs/
mv docs/zod-validation-guide.md .archive/frontend-docs/
```
**Commit**: `docs: archive frontend-heavy documentation for MVP focus`

### 0.2 Update README.md
```markdown
# Update the Tech Stack section to include:
- **Backend**: FastAPI (Python) with pandas for data processing
- **Database**: SQLite for MVP, PostgreSQL ready
- **Frontend**: Next.js 15 (existing)

# Update Getting Started section to include:
## Backend Setup
1. cd backend
2. python -m venv venv
3. source venv/bin/activate  # or venv\Scripts\activate on Windows
4. pip install -r requirements.txt
5. uvicorn app.main:app --reload

## Docker Setup
docker-compose up
```
**Commit**: `docs: update README with backend setup instructions`

### 0.3 Create Repository Structure
```bash
# Move all current files to frontend/
mkdir -p frontend
# Move everything except .git, docs, data, .claude to frontend/
mv src frontend/
mv app frontend/  
mv public frontend/
mv package*.json frontend/
mv *.config.* frontend/
mv *.json frontend/  # tsconfig, components.json etc
mv next-env.d.ts frontend/
mv scripts frontend/

# Create backend structure
mkdir -p backend/app/{api,core,db,models,schemas}
mkdir -p backend/tests
mkdir -p docker

# Keep in root
# .git/, .github/, docs/, data/, .claude/, README.md
```
**Commit**: `refactor: restructure repository for frontend/backend separation`

### 0.4 Create MVP Architecture Documentation
Create `.claude/MVP_ARCHITECTURE.md`:
```markdown
# FermPlot MVP Architecture

## Data Flow
1. User uploads CSV via frontend
2. Frontend sends file to backend API
3. Backend parses CSV with pandas (handling multiple time columns)
4. Data stored in SQLite with proper time alignment
5. Frontend requests processed data
6. Backend returns JSON for visualization

## CSV Structure Expected
The bioprocess CSVs have a specific structure with multiple time columns:
- Different measurements have different sampling frequencies
- Time columns appear before their associated measurement columns
- Online sensors (DO, pH, Temperature) sample frequently (~0.02h intervals)
- Offline measurements (OD 600, Product) sample sparsely (4h intervals)

Example structure:
- Column 0: "Time (h)" for OD 600, Product (kg)
- Column 3: "Time (h)" for DO (%), pH, Temperature, etc.
- Column 14: "Time (h)" for Glucose (g/L), Dry Cell Weight, etc.

## Data Processing Strategy
1. Identify time columns and their associated measurement columns
2. Create a unified time grid with all unique time points
3. Interpolate or fill with NULL for missing measurements
4. Preserve original column names for display purposes
5. Map to standardized database columns for storage

## API Endpoints (Phase 1-2)
- POST /api/upload - Upload CSV file
- GET /api/files - List uploaded files
- GET /api/data/{file_id} - Get processed data
- POST /api/analyze/{file_id} - Run analysis
- GET /api/export/{file_id}?format=csv|excel
```
**Commit**: `docs: create MVP architecture documentation with CSV handling details`

**Checkpoint 0**: 
```bash
# Verify structure
ls -la frontend/  # Should contain all Next.js files
ls -la backend/   # Should have app/ directory structure
ls -la .archive/  # Should contain old docs
git log --oneline -5  # Should show 5 clean commits
```

## Phase 1: Backend Foundation with Advanced CSV Parsing

### Git Branch
```bash
git checkout main
git pull origin main
git checkout -b feat/backend-foundation
```

### 1.1 Backend Dependencies Setup
Create `backend/requirements.txt`:
```txt
fastapi==0.104.1
uvicorn[standard]==0.24.0
pandas==2.1.3
numpy==1.24.3
sqlalchemy==2.0.23
python-multipart==0.0.6
pydantic==2.5.0
python-dotenv==1.0.0
aiofiles==23.2.1
openpyxl==3.1.2  # For Excel export
scipy==1.11.4    # For peak detection and interpolation
```
**Commit**: `feat(backend): add core dependencies for FastAPI and data processing`

### 1.2 Database Models (Updated for Multi-Time Column Data)
Create `backend/app/models/bioprocess.py`:
```python
from sqlalchemy import Column, String, Float, Integer, DateTime, JSON, Text, ForeignKey, Index
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
from datetime import datetime

Base = declarative_base()

class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    
    id = Column(String, primary_key=True)  # UUID
    filename = Column(String, nullable=False)
    upload_date = Column(DateTime, default=datetime.utcnow)
    file_size = Column(Integer)
    status = Column(String, default="processing")  # processing, completed, failed
    error_message = Column(Text, nullable=True)
    metadata = Column(JSON, nullable=True)  # Store column info, time ranges, etc.
    
    # Relationship to measurements
    measurements = relationship("BioprocessMeasurement", back_populates="file")

class BioprocessMeasurement(Base):
    """Store individual measurements with their time and type"""
    __tablename__ = "bioprocess_measurements"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String, ForeignKey("uploaded_files.id"), nullable=False)
    time_hours = Column(Float, nullable=False)
    variable_name = Column(String, nullable=False)  # Original column name
    variable_display_name = Column(String, nullable=False)  # For UI display
    value = Column(Float, nullable=True)
    unit = Column(String, nullable=True)
    
    # Relationship
    file = relationship("UploadedFile", back_populates="measurements")
    
    # Create index for faster queries
    __table_args__ = (
        Index('idx_file_time_var', 'file_id', 'time_hours', 'variable_name'),
    )

class ProcessedData(Base):
    """Store processed/interpolated data for faster retrieval"""
    __tablename__ = "processed_data"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String, ForeignKey("uploaded_files.id"), nullable=False)
    time_hours = Column(Float, nullable=False)
    data_json = Column(JSON, nullable=False)  # All variables at this time point
    
    __table_args__ = (
        Index('idx_file_time', 'file_id', 'time_hours'),
    )
```
**Commit**: `feat(backend): create flexible SQLAlchemy models for multi-frequency data`

### 1.3 Pydantic Schemas (Updated)
Create `backend/app/schemas/bioprocess.py`:
```python
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime

class FileUploadResponse(BaseModel):
    file_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: List[str]
    time_ranges: Dict[str, List[float]]  # Variable name -> [min_time, max_time]

class MeasurementPoint(BaseModel):
    """Single measurement at a specific time"""
    time_hours: float
    variable_name: str
    variable_display_name: str
    value: Optional[float]
    unit: Optional[str]

class TimeSeriesData(BaseModel):
    """Time series for a single variable"""
    variable_name: str
    variable_display_name: str
    unit: Optional[str]
    times: List[float]
    values: List[Optional[float]]

class BioprocessDataResponse(BaseModel):
    file_id: str
    filename: str
    unified_time: List[float]  # All unique time points
    variables: List[TimeSeriesData]  # Each variable's time series
    metadata: Dict[str, Any]
```
**Commit**: `feat(backend): add flexible Pydantic schemas for time series data`

### 1.4 Advanced CSV Processor
Create `backend/app/core/csv_processor.py`:
```python
import pandas as pd
import numpy as np
from typing import Dict, List, Any, Tuple, Optional
import logging
import re

logger = logging.getLogger(__name__)

class CSVProcessor:
    """Handles complex bioprocess CSV parsing with multiple time columns"""
    
    def __init__(self):
        self.time_pattern = re.compile(r'time\s*\(h\)', re.IGNORECASE)
        
    def process_file(self, file_path: str) -> Dict[str, Any]:
        """Parse CSV with multiple time columns and different sampling frequencies"""
        try:
            # Read CSV
            df = pd.read_csv(file_path)
            
            # Identify time columns and their associated variables
            time_groups = self._identify_time_groups(df)
            
            # Process each time group
            all_measurements = []
            unified_time_points = set()
            
            for time_col_idx, variable_cols in time_groups.items():
                time_col_name = df.columns[time_col_idx]
                time_data = df[time_col_name].dropna()
                
                for var_col_idx in variable_cols:
                    var_col_name = df.columns[var_col_idx]
                    var_data = df[var_col_name]
                    
                    # Extract unit from column name if present
                    unit = self._extract_unit(var_col_name)
                    
                    # Create measurements for non-null values
                    for i, (time_val, var_val) in enumerate(zip(time_data, var_data)):
                        if pd.notna(time_val) and pd.notna(var_val):
                            unified_time_points.add(float(time_val))
                            all_measurements.append({
                                'time_hours': float(time_val),
                                'variable_name': self._standardize_name(var_col_name),
                                'variable_display_name': var_col_name,  # Preserve original
                                'value': float(var_val),
                                'unit': unit
                            })
            
            # Sort time points
            unified_time = sorted(list(unified_time_points))
            
            # Group measurements by variable
            variables_data = self._group_by_variable(all_measurements)
            
            # Calculate metadata
            metadata = {
                'total_rows': len(df),
                'original_columns': list(df.columns),
                'time_columns_found': len(time_groups),
                'variables_found': len(variables_data),
                'time_range': [min(unified_time), max(unified_time)] if unified_time else [0, 0],
                'unified_time_points': len(unified_time)
            }
            
            return {
                'success': True,
                'measurements': all_measurements,
                'unified_time': unified_time,
                'variables': variables_data,
                'metadata': metadata
            }
            
        except Exception as e:
            logger.error(f"CSV processing failed: {str(e)}")
            return {
                'success': False,
                'error': str(e),
                'measurements': [],
                'metadata': {}
            }
    
    def _identify_time_groups(self, df: pd.DataFrame) -> Dict[int, List[int]]:
        """Identify time columns and their associated measurement columns"""
        time_groups = {}
        current_time_col = None
        
        for i, col in enumerate(df.columns):
            if self.time_pattern.search(col):
                # Found a time column
                current_time_col = i
                time_groups[i] = []
            elif current_time_col is not None:
                # This column belongs to the current time group
                # Check if it's not another time column and has data
                if not self.time_pattern.search(col) and df[col].notna().any():
                    time_groups[current_time_col].append(i)
        
        return time_groups
    
    def _extract_unit(self, column_name: str) -> Optional[str]:
        """Extract unit from column name (e.g., 'DO (%)' -> '%')"""
        match = re.search(r'\(([^)]+)\)', column_name)
        return match.group(1) if match else None
    
    def _standardize_name(self, column_name: str) -> str:
        """Create standardized variable name for database storage"""
        # Remove units in parentheses
        name = re.sub(r'\([^)]+\)', '', column_name)
        # Convert to snake_case
        name = name.strip().lower()
        name = re.sub(r'[^\w\s]', '', name)
        name = re.sub(r'\s+', '_', name)
        return name
    
    def _group_by_variable(self, measurements: List[Dict]) -> List[Dict]:
        """Group measurements by variable for time series format"""
        from collections import defaultdict
        
        grouped = defaultdict(lambda: {
            'times': [],
            'values': [],
            'display_name': '',
            'unit': None
        })
        
        for m in measurements:
            var_name = m['variable_name']
            grouped[var_name]['times'].append(m['time_hours'])
            grouped[var_name]['values'].append(m['value'])
            grouped[var_name]['display_name'] = m['variable_display_name']
            grouped[var_name]['unit'] = m['unit']
        
        # Convert to list format
        result = []
        for var_name, data in grouped.items():
            # Sort by time
            sorted_pairs = sorted(zip(data['times'], data['values']))
            times, values = zip(*sorted_pairs) if sorted_pairs else ([], [])
            
            result.append({
                'variable_name': var_name,
                'variable_display_name': data['display_name'],
                'unit': data['unit'],
                'times': list(times),
                'values': list(values)
            })
        
        return result
    
    def validate_csv(self, df: pd.DataFrame) -> List[str]:
        """Validate CSV has required structure"""
        errors = []
        
        # Check for at least one time column
        time_cols = [col for col in df.columns if self.time_pattern.search(col)]
        if not time_cols:
            errors.append("No time column found (expected 'Time (h)' or similar)")
        
        # Check for numeric data
        non_time_cols = [col for col in df.columns if not self.time_pattern.search(col)]
        if not non_time_cols:
            errors.append("No measurement columns found")
        
        # Check if columns have any non-null data
        for col in non_time_cols:
            if df[col].notna().sum() == 0:
                errors.append(f"Column '{col}' has no data")
        
        return errors
```
**Commit**: `feat(backend): implement advanced CSV processor for multi-frequency data`

### 1.5 Database Setup (Updated)
Create `backend/app/db/database.py`:
```python
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import os
from pathlib import Path

# Create data directory if not exists
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

DATABASE_URL = f"sqlite:///./data/fermplot.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Create tables
from app.models.bioprocess import Base
Base.metadata.create_all(bind=engine)
```
**Commit**: `feat(backend): setup SQLite database with SQLAlchemy`

### 1.6 Upload Endpoint (Updated)
Create `backend/app/api/endpoints/upload.py`:
```python
from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session
import uuid
import shutil
from pathlib import Path
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.schemas.bioprocess import FileUploadResponse
from app.core.csv_processor import CSVProcessor
import logging

logger = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)

@router.post("/upload", response_model=FileUploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    # Validate file type
    if not file.filename.endswith(('.csv', '.CSV')):
        raise HTTPException(400, "Only CSV files are supported")
    
    # Generate unique ID
    file_id = str(uuid.uuid4())
    file_path = UPLOAD_DIR / f"{file_id}_{file.filename}"
    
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
        filename=file.filename,
        file_size=file_path.stat().st_size,
        status="completed",
        metadata=result['metadata']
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
```
**Commit**: `feat(backend): implement file upload with multi-frequency data handling`

### 1.7 Data Retrieval Endpoint
Create `backend/app/api/endpoints/data.py`:
```python
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.schemas.bioprocess import BioprocessDataResponse, TimeSeriesData
from typing import List, Dict
import numpy as np

router = APIRouter()

@router.get("/data/{file_id}", response_model=BioprocessDataResponse)
async def get_file_data(
    file_id: str,
    db: Session = Depends(get_db)
):
    # Check file exists
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")
    
    # Get all measurements for this file
    measurements = db.query(BioprocessMeasurement).filter(
        BioprocessMeasurement.file_id == file_id
    ).order_by(
        BioprocessMeasurement.variable_name,
        BioprocessMeasurement.time_hours
    ).all()
    
    # Group by variable
    variables_dict = {}
    unified_time_set = set()
    
    for m in measurements:
        unified_time_set.add(m.time_hours)
        
        if m.variable_name not in variables_dict:
            variables_dict[m.variable_name] = {
                'variable_name': m.variable_name,
                'variable_display_name': m.variable_display_name,
                'unit': m.unit,
                'times': [],
                'values': []
            }
        
        variables_dict[m.variable_name]['times'].append(m.time_hours)
        variables_dict[m.variable_name]['values'].append(m.value)
    
    # Convert to sorted lists
    unified_time = sorted(list(unified_time_set))
    variables = list(variables_dict.values())
    
    return BioprocessDataResponse(
        file_id=file_id,
        filename=file_record.filename,
        unified_time=unified_time,
        variables=variables,
        metadata=file_record.metadata or {}
    )

@router.get("/data/{file_id}/interpolated")
async def get_interpolated_data(
    file_id: str,
    max_points: int = 1000,
    db: Session = Depends(get_db)
):
    """Get data interpolated to a common time grid for visualization"""
    # Get raw data first
    raw_data = await get_file_data(file_id, db)
    
    # Create common time grid
    if raw_data.unified_time:
        time_min = min(raw_data.unified_time)
        time_max = max(raw_data.unified_time)
        
        # Create evenly spaced time points
        if len(raw_data.unified_time) > max_points:
            # Downsample if too many points
            time_grid = np.linspace(time_min, time_max, max_points).tolist()
        else:
            time_grid = raw_data.unified_time
        
        # Interpolate each variable to common grid
        interpolated_data = {}
        for var in raw_data.variables:
            if len(var['times']) > 1:
                # Linear interpolation for variables with multiple points
                interpolated_values = np.interp(
                    time_grid,
                    var['times'],
                    var['values']
                )
                interpolated_data[var['variable_display_name']] = interpolated_values.tolist()
            elif len(var['times']) == 1:
                # Single point - use nearest neighbor
                interpolated_data[var['variable_display_name']] = [
                    var['values'][0] if abs(t - var['times'][0]) < 0.1 else None
                    for t in time_grid
                ]
        
        return {
            'file_id': file_id,
            'time_grid': time_grid,
            'data': interpolated_data,
            'metadata': raw_data.metadata
        }
    
    return {
        'file_id': file_id,
        'time_grid': [],
        'data': {},
        'metadata': {}
    }
```
**Commit**: `feat(backend): add data retrieval endpoints with interpolation support`

### 1.8 Main Application
Create `backend/app/main.py`:
```python
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.endpoints import upload, data

app = FastAPI(title="FermPlot API", version="0.1.0")

# CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(data.router, prefix="/api", tags=["data"])

@app.get("/")
def read_root():
    return {"message": "FermPlot API is running"}

@app.get("/health")
def health_check():
    return {"status": "healthy"}
```
**Commit**: `feat(backend): create FastAPI application with CORS support`

**Checkpoint 1**: 
```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload

# Test with curl
curl http://localhost:8000/
# Expected: {"message": "FermPlot API is running"}

# Test file upload
curl -X POST -F "file=@../data/synthetic_data/synthetic_data_01.csv" \
  http://localhost:8000/api/upload
# Expected: {"file_id": "uuid", "status": "completed", "time_ranges": {...}}

# Test data retrieval
FILE_ID=<from previous response>
curl http://localhost:8000/api/data/$FILE_ID
# Expected: JSON with variables array containing time series data
```

## Phase 2: Frontend Integration (Updated for New Data Structure)

### Git Branch
```bash
git checkout main
git pull origin main  
git checkout -b feat/frontend-integration
```

### 2.1 Update Upload Component
Edit `frontend/src/features/upload/components/file-upload.tsx`:
```typescript
// Add actual upload logic with better error handling
const handleUpload = async (file: File) => {
  const formData = new FormData();
  formData.append('file', file);
  
  setUploading(true);
  setError(null);
  
  try {
    const response = await fetch('http://localhost:8000/api/upload', {
      method: 'POST',
      body: formData,
    });
    
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || 'Upload failed');
    }
    
    const data = await response.json();
    console.log('Upload successful:', data);
    
    // Show time ranges for each variable
    if (data.time_ranges) {
      console.log('Variable time ranges:', data.time_ranges);
    }
    
    // Navigate to analytics with file_id
    router.push(`/analytics?file=${data.file_id}`);
  } catch (error) {
    console.error('Upload error:', error);
    setError(error.message);
  } finally {
    setUploading(false);
  }
};
```
**Commit**: `feat(frontend): connect file upload to backend API with error handling`

### 2.2 Create Data Fetching Hook
Create `frontend/src/features/analytics/hooks/use-bioprocess-data.ts`:
```typescript
import { useEffect, useState } from 'react';

interface TimeSeriesVariable {
  variable_name: string;
  variable_display_name: string;
  unit: string | null;
  times: number[];
  values: (number | null)[];
}

interface BioprocessData {
  file_id: string;
  filename: string;
  unified_time: number[];
  variables: TimeSeriesVariable[];
  metadata: Record<string, any>;
}

export function useBioprocessData(fileId: string | null) {
  const [data, setData] = useState<BioprocessData | null>(null);
  const [interpolatedData, setInterpolatedData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  
  useEffect(() => {
    if (!fileId) {
      setLoading(false);
      return;
    }
    
    const fetchData = async () => {
      try {
        // Fetch raw data
        const response = await fetch(`http://localhost:8000/api/data/${fileId}`);
        if (!response.ok) throw new Error('Failed to fetch data');
        const rawData = await response.json();
        setData(rawData);
        
        // Also fetch interpolated data for charts
        const interpResponse = await fetch(
          `http://localhost:8000/api/data/${fileId}/interpolated`
        );
        if (interpResponse.ok) {
          const interpData = await interpResponse.json();
          setInterpolatedData(interpData);
        }
      } catch (err) {
        setError(err.message);
      } finally {
        setLoading(false);
      }
    };
    
    fetchData();
  }, [fileId]);
  
  return { data, interpolatedData, loading, error };
}
```
**Commit**: `feat(frontend): add hook for fetching multi-frequency bioprocess data`

### 2.3 Update Analytics Chart
Edit `frontend/src/features/analytics/components/bioprocess-chart-echarts.tsx`:
```typescript
// Update to handle new data structure with variable display names
export function BioprocessChart({ fileId }: { fileId: string }) {
  const { data, interpolatedData, loading, error } = useBioprocessData(fileId);
  
  if (loading) return <ChartSkeleton />;
  if (error) return <div>Error: {error}</div>;
  if (!data) return <div>No data available</div>;
  
  // Find key variables to display
  const findVariable = (name: string) => 
    data.variables.find(v => 
      v.variable_name.toLowerCase().includes(name.toLowerCase())
    );
  
  const od600 = findVariable('od_600');
  const doPercent = findVariable('do');
  const pH = findVariable('ph');
  const temperature = findVariable('temperature');
  
  // Build chart series
  const series = [];
  const yAxis = [];
  
  if (od600) {
    series.push({
      name: od600.variable_display_name, // Use original display name
      type: 'line',
      data: od600.times.map((t, i) => [t, od600.values[i]]),
      yAxisIndex: 0,
      connectNulls: false
    });
    yAxis.push({
      type: 'value',
      name: od600.variable_display_name,
      position: 'left'
    });
  }
  
  if (doPercent) {
    series.push({
      name: doPercent.variable_display_name,
      type: 'line',
      data: doPercent.times.map((t, i) => [t, doPercent.values[i]]),
      yAxisIndex: yAxis.length,
      connectNulls: true, // DO is continuous
      lineStyle: { width: 1 }
    });
    yAxis.push({
      type: 'value',
      name: doPercent.variable_display_name,
      position: yAxis.length === 0 ? 'left' : 'right',
      axisLabel: { formatter: '{value}%' }
    });
  }
  
  const chartOption = {
    title: {
      text: `Bioprocess Data: ${data.filename}`,
      left: 'center'
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' }
    },
    legend: {
      bottom: 0,
      data: series.map(s => s.name)
    },
    xAxis: {
      type: 'value',
      name: 'Time (h)',
      min: 0
    },
    yAxis: yAxis,
    series: series,
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      { type: 'slider', start: 0, end: 100 }
    ]
  };
  
  return <ReactECharts option={chartOption} style={{ height: '500px' }} />;
}
```
**Commit**: `feat(frontend): update chart to display multi-frequency data with original names`

**Checkpoint 2**:
```javascript
// Using Playwright MCP
await page.goto('http://localhost:3000/upload');
await page.setInputFiles('input[type="file"]', '../data/synthetic_data/synthetic_data_01.csv');
await page.click('button:has-text("Upload")');
await page.waitForURL('**/analytics?file=*');
// Expected: Redirects to analytics with file_id

await page.waitForSelector('.echarts-chart');
const chartTitle = await page.textContent('.echarts-chart');
// Expected: Chart displays with "synthetic_data_01.csv" in title

// Verify legend shows original column names
const legend = await page.$$eval('.echarts-legend', els => els.map(el => el.textContent));
// Expected: Contains "OD 600", "DO (%)", etc.
```

## Phase 3: Backend Analysis Features (Updated)

### Git Branch
```bash
git checkout main
git pull origin main
git checkout -b feat/analysis-features
```

### 3.1 Analysis Calculations (Updated for Sparse Data)
Create `backend/app/core/calculations.py`:
```python
import numpy as np
import pandas as pd
from scipy.signal import find_peaks
from scipy.interpolate import interp1d
from typing import Dict, List, Tuple, Optional

class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data"""
    
    @staticmethod
    def calculate_growth_rate(time: List[float], biomass: List[float]) -> Dict:
        """Calculate specific growth rate (μ) during exponential phase"""
        if len(time) < 3 or len(biomass) < 3:
            return {
                'growth_rate': None,
                'r_squared': None,
                'exponential_phase': (None, None),
                'doubling_time': None,
                'error': 'Insufficient data points'
            }
        
        # Remove None values
        valid_pairs = [(t, b) for t, b in zip(time, biomass) if b is not None and b > 0]
        if len(valid_pairs) < 3:
            return {
                'growth_rate': None,
                'r_squared': None,
                'exponential_phase': (None, None),
                'doubling_time': None,
                'error': 'Insufficient valid data points'
            }
        
        t, x = zip(*valid_pairs)
        t = np.array(t)
        x = np.array(x)
        
        # Take log of biomass
        log_x = np.log(x)
        
        # Find exponential phase using sliding window
        window_size = min(5, len(t))  # Adjust window size for sparse data
        best_r2 = 0
        best_slope = 0
        best_range = (0, 0)
        
        for i in range(len(t) - window_size + 1):
            t_window = t[i:i+window_size]
            log_x_window = log_x[i:i+window_size]
            
            # Linear regression
            coeffs = np.polyfit(t_window, log_x_window, 1)
            slope = coeffs[0]
            
            # Calculate R²
            y_pred = np.polyval(coeffs, t_window)
            ss_res = np.sum((log_x_window - y_pred) ** 2)
            ss_tot = np.sum((log_x_window - np.mean(log_x_window)) ** 2)
            r2 = 1 - (ss_res / (ss_tot + 1e-10))
            
            if r2 > best_r2 and slope > 0:  # Only consider positive growth
                best_r2 = r2
                best_slope = slope
                best_range = (float(t[i]), float(t[i+window_size-1]))
        
        return {
            'growth_rate': best_slope if best_slope > 0 else None,
            'r_squared': best_r2,
            'exponential_phase': best_range,
            'doubling_time': np.log(2) / best_slope if best_slope > 0 else None
        }
    
    @staticmethod
    def calculate_yield(
        product: List[float], 
        substrate: List[float],
        time: List[float]
    ) -> Dict:
        """Calculate yield coefficient accounting for sparse measurements"""
        # Remove None values and align time points
        valid_product = [(t, p) for t, p in zip(time, product) if p is not None]
        valid_substrate = [(t, s) for t, s in zip(time, substrate) if s is not None]
        
        if not valid_product or not valid_substrate:
            return {'yield': None, 'error': 'No valid data'}
        
        # Get initial and final values
        product_initial = min(valid_product, key=lambda x: x[0])[1]
        product_final = max(valid_product, key=lambda x: x[0])[1]
        substrate_initial = min(valid_substrate, key=lambda x: x[0])[1]
        substrate_final = max(valid_substrate, key=lambda x: x[0])[1]
        
        substrate_consumed = substrate_initial - substrate_final
        product_formed = product_final - product_initial
        
        if substrate_consumed <= 0:
            return {'yield': 0, 'substrate_consumed': 0, 'product_formed': product_formed}
        
        return {
            'yield': product_formed / substrate_consumed,
            'substrate_consumed': substrate_consumed,
            'product_formed': product_formed
        }
    
    @staticmethod
    def detect_peaks(time: List[float], values: List[float]) -> Dict:
        """Detect peaks in sparse time series data"""
        # Remove None values
        valid_pairs = [(t, v) for t, v in zip(time, values) if v is not None]
        
        if len(valid_pairs) < 3:
            return {'peak_indices': [], 'peak_times': [], 'peak_values': []}
        
        t, v = zip(*valid_pairs)
        v_array = np.array(v)
        
        # Detect peaks
        peaks, properties = find_peaks(
            v_array, 
            height=np.mean(v_array),
            distance=max(1, len(v_array) // 10)  # Minimum distance between peaks
        )
        
        peak_times = [t[i] for i in peaks]
        peak_values = [v[i] for i in peaks]
        
        return {
            'peak_indices': peaks.tolist(),
            'peak_times': peak_times,
            'peak_values': peak_values
        }
```
**Commit**: `feat(backend): implement bioprocess calculations for sparse data`

### 3.2 Analysis Endpoint (Updated)
Create `backend/app/api/endpoints/analysis.py`:
```python
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.models.bioprocess import BioprocessMeasurement, UploadedFile
from app.core.calculations import BioprocessCalculator
from typing import Dict, List

router = APIRouter()

@router.post("/analyze/{file_id}")
async def analyze_data(
    file_id: str,
    db: Session = Depends(get_db)
):
    # Check file exists
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")
    
    # Get all measurements
    measurements = db.query(BioprocessMeasurement).filter(
        BioprocessMeasurement.file_id == file_id
    ).all()
    
    if not measurements:
        raise HTTPException(404, "No data found for file")
    
    # Group by variable
    variables = {}
    for m in measurements:
        if m.variable_name not in variables:
            variables[m.variable_name] = {
                'times': [],
                'values': [],
                'display_name': m.variable_display_name,
                'unit': m.unit
            }
        variables[m.variable_name]['times'].append(m.time_hours)
        variables[m.variable_name]['values'].append(m.value)
    
    calculator = BioprocessCalculator()
    results = {
        'file_id': file_id,
        'filename': file_record.filename,
        'analyses': {}
    }
    
    # Growth rate calculation (using OD or biomass data)
    biomass_var = None
    for var_name in ['od_600', 'dry_cell_weight', 'biomass']:
        if var_name in variables:
            biomass_var = variables[var_name]
            break
    
    if biomass_var:
        growth_analysis = calculator.calculate_growth_rate(
            biomass_var['times'],
            biomass_var['values']
        )
        results['analyses']['growth_rate'] = {
            **growth_analysis,
            'variable_used': biomass_var['display_name']
        }
    
    # Yield calculation
    product_var = None
    substrate_var = None
    
    for var_name in ['product_kg', 'product_concentration']:
        if var_name in variables:
            product_var = variables[var_name]
            break
    
    for var_name in ['glucose', 'glucose_g_l']:
        if var_name in variables:
            substrate_var = variables[var_name]
            break
    
    if product_var and substrate_var:
        # Find common time points or interpolate
        yield_analysis = calculator.calculate_yield(
            product_var['values'],
            substrate_var['values'],
            product_var['times']  # Assuming same time points for now
        )
        results['analyses']['yield'] = {
            **yield_analysis,
            'product_variable': product_var['display_name'],
            'substrate_variable': substrate_var['display_name']
        }
    
    # Peak detection for key variables
    peaks_analysis = {}
    for var_name, var_data in variables.items():
        if var_name in ['od_600', 'do', 'cer', 'product_concentration']:
            peaks = calculator.detect_peaks(var_data['times'], var_data['values'])
            if peaks['peak_times']:
                peaks_analysis[var_data['display_name']] = peaks
    
    if peaks_analysis:
        results['analyses']['peaks'] = peaks_analysis
    
    return results
```
**Commit**: `feat(backend): add comprehensive analysis endpoint for bioprocess data`

**Checkpoint 3**:
```python
# Test with pytest
# backend/tests/test_calculations.py
import pytest
from app.core.calculations import BioprocessCalculator

def test_growth_rate_with_sparse_data():
    # Sparse time points (every 4 hours)
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, 0.4, 1.6, 5.5, 15.9, 47.6]
    
    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)
    
    assert result['growth_rate'] is not None
    assert result['growth_rate'] > 0
    assert result['r_squared'] > 0.9
    assert result['doubling_time'] is not None

def test_yield_calculation_with_different_time_points():
    # Product measured every 4 hours
    product_time = [0, 4, 8, 12, 16]
    product = [0, 0.01, 0.02, 0.08, 0.24]
    
    # Substrate measured every 4 hours  
    substrate_time = [0, 4, 8, 12, 16]
    substrate = [13.72, 12.52, 7.43, 0.01, 0.05]
    
    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)
    
    assert result['yield'] is not None
    assert result['substrate_consumed'] > 0
    assert result['product_formed'] > 0

# Run: pytest backend/tests/
```

## Phases 4-5: Docker & Export (Same structure but with updated models)

[Previous Phase 4 and 5 remain largely the same, just ensure the export endpoint handles the new data structure properly]

## Git Workflow Summary

### Atomic Commit Structure
Each feature should have small, focused commits:
```bash
# Bad - too many changes in one commit
git commit -m "Add backend"

# Good - atomic commits
git commit -m "feat(backend): add CSV time column detection"
git commit -m "feat(backend): implement measurement grouping by time"
git commit -m "test(backend): add tests for sparse data handling"
```

### Branch Protection Rules
- Never commit directly to main
- Each phase is a separate feature branch
- PRs require passing tests
- Squash commits when merging if needed

## Updated TODO.md Structure

```markdown
## Phase 0: Documentation & Restructuring ✅
☐ Create implementation plan and update TODO (FIRST COMMIT)
☐ Archive outdated frontend docs
☐ Update README with backend info
☐ Move frontend files to frontend/
☐ Create backend directory structure
☐ Create MVP architecture doc

## Phase 1: Backend Foundation
☐ Setup FastAPI with dependencies
☐ Create flexible SQLAlchemy models for multi-frequency data
☐ Implement advanced CSV processor with time column detection
☐ Create upload endpoint with proper data handling
☐ Add data retrieval with interpolation support
☐ Test: Upload CSV with multiple time columns

## Phase 2: Frontend Integration
☐ Connect upload to backend API
☐ Create data fetching hook for new structure
☐ Update chart to display with original variable names
☐ Handle sparse vs dense data visualization
☐ Test: Upload and visualize multi-frequency data

## Phase 3: Analysis Features
☐ Implement growth rate for sparse data
☐ Add yield calculation with time alignment
☐ Create peak detection for time series
☐ Add comprehensive analysis endpoint
☐ Test: Verify calculations with real data

## Phase 4: Docker Deployment
☐ Create backend Dockerfile
☐ Create frontend Dockerfile
☐ Setup docker-compose
☐ Configure volumes for data persistence
☐ Test: Full stack with docker-compose up

## Phase 5: MVP Polish
☐ Add CSV/Excel export with original formatting
☐ Implement comprehensive error handling
☐ Add data validation for bioprocess CSVs
☐ Create user documentation
☐ Run integration tests with sample data
```

This updated plan properly handles the complex multi-frequency bioprocess data structure while preserving original column names for display.