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