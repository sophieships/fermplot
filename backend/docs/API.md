# FermPlot API Documentation

RESTful API for bioprocess data upload, processing, and analysis.

## Base URL

- **Development**: `http://localhost:8100`
- **Production**: Depends on deployment configuration

## Authentication

Currently, no authentication is required. CORS is configured to allow requests from specified origins.

## Interactive Documentation

When the server is running, interactive API documentation is available at:

- **Swagger UI**: `http://localhost:8100/docs`
- **ReDoc**: `http://localhost:8100/redoc`

## Common Response Format

### Success Response

Most endpoints return JSON responses with appropriate HTTP status codes:

- `200` - Success
- `201` - Created  
- `400` - Bad Request (validation errors)
- `404` - Not Found
- `500` - Internal Server Error

### Error Response

```json
{
  "detail": "Error message description"
}
```

## Endpoints

### Health Check

#### `GET /health`

Check API readiness and verify database connectivity.

**Successful response (`200`):**

```json
{
  "status": "healthy",
  "database": "connected"
}
```

**Database unavailable (`503`):**

```json
{
  "status": "unhealthy",
  "database": "disconnected"
}
```

**Example:**
```bash
curl http://localhost:8100/health
```

---

## File Upload

### `POST /api/upload`

Upload and process a bioprocess CSV file.

**Request:**

- **Content-Type**: `multipart/form-data`
- **Body**: Form data with `file` field containing CSV file

**CSV File Requirements:**

- File extension must be `.csv`
- Must contain bioprocess data with time columns
- Supports mixed sampling frequencies
- Column headers may include units (e.g., "DO (%)", "OD 600")

**Response Model**: `FileUploadResponse`

```json
{
  "file_id": "string",
  "filename": "string", 
  "status": "string",
  "rows_processed": 0,
  "columns_detected": ["string"],
  "time_ranges": {
    "variable_name": [0.0, 100.0]
  }
}
```

**Example:**

```bash
curl -X POST "http://localhost:8100/api/upload" \
  -H "Content-Type: multipart/form-data" \
  -F "file=@sample-data/synthetic_data_01.csv"
```

**Response:**
```json
{
  "file_id": "123e4567-e89b-12d3-a456-426614174000",
  "filename": "synthetic_data_01.csv",
  "status": "completed",
  "rows_processed": 2500,
  "columns_detected": [
    "Time (h)",
    "DO (%)",
    "pH",
    "Temperature (°C)", 
    "OD 600",
    "Glucose (g/L)",
    "Product (mg/L)"
  ],
  "time_ranges": {
    "DO (%)": [0.0, 96.5],
    "pH": [0.0, 96.5],
    "Temperature (°C)": [0.0, 96.5],
    "OD 600": [0.0, 96.0],
    "Glucose (g/L)": [0.0, 96.0],
    "Product (mg/L)": [0.0, 96.0]
  }
}
```

---

## Data Retrieval

### `GET /api/data/{file_id}`

Retrieve processed bioprocess data for a specific file.

**Parameters:**

- `file_id` (path, required): UUID of uploaded file

**Response Model**: `BioprocessDataResponse`

```json
{
  "file_id": "string",
  "filename": "string",
  "unified_time": [0.0],
  "variables": [
    {
      "variable_name": "string",
      "variable_display_name": "string", 
      "unit": "string",
      "times": [0.0],
      "values": [0.0]
    }
  ],
  "metadata": {}
}
```

**Example:**

```bash
curl "http://localhost:8100/api/data/123e4567-e89b-12d3-a456-426614174000"
```

**Response:**
```json
{
  "file_id": "123e4567-e89b-12d3-a456-426614174000",
  "filename": "synthetic_data_01.csv",
  "unified_time": [0.0, 0.02, 0.04, 4.0, 8.0, 96.0],
  "variables": [
    {
      "variable_name": "do",
      "variable_display_name": "DO (%)",
      "unit": "%",
      "times": [0.0, 0.02, 0.04, 0.06],
      "values": [100.0, 98.5, 97.2, 96.1]
    },
    {
      "variable_name": "od_600", 
      "variable_display_name": "OD 600",
      "unit": null,
      "times": [0.0, 4.0, 8.0, 12.0],
      "values": [0.1, 1.2, 2.8, 5.1]
    }
  ],
  "metadata": {
    "total_rows": 2500,
    "original_columns": ["Time (h)", "DO (%)", "pH", "OD 600"],
    "processing_info": "Processed with multiple time frequency detection"
  }
}
```

### `GET /api/data/{file_id}/interpolated`

Get data interpolated to a common time grid for visualization.

**Parameters:**

- `file_id` (path, required): UUID of uploaded file
- `max_points` (query, optional): Maximum number of points to return (default: 1000)

**Response:**

```json
{
  "file_id": "string",
  "time_grid": [0.0],
  "data": {
    "variable_name": [0.0]
  },
  "metadata": {}
}
```

**Example:**

```bash
curl "http://localhost:8100/api/data/123e4567-e89b-12d3-a456-426614174000/interpolated?max_points=500"
```

**Response:**
```json
{
  "file_id": "123e4567-e89b-12d3-a456-426614174000",
  "time_grid": [0.0, 0.19, 0.38, 0.57, 96.0],
  "data": {
    "DO (%)": [100.0, 98.8, 97.6, 96.4, 45.2],
    "OD 600": [0.1, 0.3, 0.8, 1.5, 8.9],
    "pH": [7.0, 7.1, 7.0, 6.9, 6.2]
  },
  "metadata": {
    "interpolation_method": "linear",
    "original_points": 2500,
    "interpolated_points": 500
  }
}
```

---

## Data Analysis

### `POST /api/analyze/{file_id}`

Perform statistical analysis on bioprocess data.

**Parameters:**

- `file_id` (path, required): UUID of uploaded file

**Request Body:** Currently no body parameters required. Analysis is automatically performed on available data.

**Response:**

```json
{
  "file_id": "string",
  "filename": "string", 
  "analyses": {
    "growth_rate": {
      "max_growth_rate": 0.0,
      "doubling_time": 0.0,
      "exponential_phase": [0.0, 0.0],
      "variable_used": "string"
    },
    "yield": {
      "yield_coefficient": 0.0,
      "max_yield": 0.0,
      "product_variable": "string",
      "substrate_variable": "string"
    },
    "peaks": {
      "variable_name": {
        "peak_times": [0.0],
        "peak_values": [0.0],
        "peak_count": 0
      }
    }
  }
}
```

**Example:**

```bash
curl -X POST "http://localhost:8100/api/analyze/123e4567-e89b-12d3-a456-426614174000" \
  -H "Content-Type: application/json"
```

**Response:**
```json
{
  "file_id": "123e4567-e89b-12d3-a456-426614174000",
  "filename": "synthetic_data_01.csv",
  "analyses": {
    "growth_rate": {
      "max_growth_rate": 0.285,
      "doubling_time": 2.43,
      "exponential_phase": [8.0, 24.0],
      "r_squared": 0.987,
      "variable_used": "OD 600"
    },
    "yield": {
      "yield_coefficient": 0.42,
      "max_yield": 0.48,
      "efficiency": 0.875,
      "product_variable": "Product (mg/L)",
      "substrate_variable": "Glucose (g/L)"
    },
    "peaks": {
      "DO (%)": {
        "peak_times": [0.0, 48.2],
        "peak_values": [100.0, 65.3],
        "peak_count": 2
      },
      "OD 600": {
        "peak_times": [72.5],
        "peak_values": [8.9],
        "peak_count": 1
      }
    }
  }
}
```

---

## Ingestion Pipeline

### `GET /api/runs/{run_id}/ingestions`

List ingestion jobs for a run (via DataSource join).

**Parameters:**

- `run_id` (path, required): UUID of the run

**Response Model**: `RunIngestionHistoryResponse`

```json
{
  "run_id": "string",
  "jobs": [
    {
      "id": "string",
      "data_source_id": "string",
      "status": "completed",
      "current_step": "curate",
      "created_at": "2026-01-26T00:00:00Z",
      "completed_at": "2026-01-26T00:00:05Z"
    }
  ]
}
```

### `GET /api/ingestions/{job_id}`

Get detailed status of a single ingestion job, including per-step timing and counts.

**Parameters:**

- `job_id` (path, required): UUID of the ingestion job

**Response Model**: `IngestionJobDetail`

```json
{
  "id": "string",
  "data_source_id": "string",
  "status": "completed",
  "current_step": "curate",
  "step_details": {
    "intake": {"file_path": "/uploads/file.csv", "checksum": "abc123", "elapsed_seconds": 0.001},
    "parse": {"rows_parsed": 500, "elapsed_seconds": 0.12},
    "normalize": {"columns_resolved": 5, "rows_normalized": 500, "elapsed_seconds": 0.08},
    "validate": {"rows_validated": 500, "rows_flagged": 2, "elapsed_seconds": 0.03},
    "curate": {"rows_curated": 500, "elapsed_seconds": 0.05}
  },
  "error_message": null,
  "error_detail": null,
  "started_at": "2026-01-26T00:00:00Z",
  "completed_at": "2026-01-26T00:00:05Z",
  "created_at": "2026-01-26T00:00:00Z",
  "updated_at": "2026-01-26T00:00:05Z"
}
```

### `POST /api/ingestions/{data_source_id}/reprocess`

Trigger reprocessing of a data source through the full pipeline. Deletes existing raw, normalized, and curated rows while preserving confirmed metric mappings.

**Parameters:**

- `data_source_id` (path, required): UUID of the data source

**Response Model**: `IngestionJobDetail` (same as above)

**Example:**

```bash
curl -X POST "http://localhost:8100/api/ingestions/{data_source_id}/reprocess" \
  -H "X-API-Key: your-api-key"
```

---

## Data Models

### TimeSeriesData

Individual variable time series data.

```json
{
  "variable_name": "string",        // Internal name (e.g., "do", "od_600")
  "variable_display_name": "string", // Display name (e.g., "DO (%)")
  "unit": "string",                 // Unit of measurement (optional)
  "times": [0.0],                  // Time points in hours
  "values": [0.0]                  // Measurement values (may contain nulls)
}
```

### BioprocessDataResponse

Complete dataset response.

```json
{
  "file_id": "string",
  "filename": "string",
  "unified_time": [0.0],           // All unique time points across variables
  "variables": [TimeSeriesData],    // Array of time series data
  "metadata": {                    // File processing metadata
    "total_rows": 0,
    "original_columns": ["string"],
    "processing_info": "string"
  }
}
```

### FileUploadResponse

Upload operation result.

```json
{
  "file_id": "string",             // UUID for future operations
  "run_id": "string",              // UUID of the created run
  "filename": "string",            // Original filename
  "status": "string",              // Processing status
  "rows_processed": 0,             // Number of data rows processed
  "columns_detected": ["string"],  // Original CSV columns
  "time_ranges": {                 // Time range for each variable
    "variable_name": [0.0, 100.0] // [min_time, max_time]
  },
  "job_id": "string"              // UUID of the ingestion pipeline job (nullable)
}
```

---

## Error Handling

### Common Errors

#### 400 Bad Request

**File Upload Errors:**
```json
{
  "detail": "Only CSV files are supported"
}
```

```json
{
  "detail": "Failed to process CSV: Invalid time column format"
}
```

#### 404 Not Found

**File Not Found:**
```json
{
  "detail": "File not found"
}
```

**No Data Found:**
```json
{
  "detail": "No data found for file"
}
```

### Handling Large Files

- Files are processed asynchronously during upload
- Large files may take additional time to process
- Monitor the `status` field in responses
- Consider implementing polling for status updates

### Rate Limiting

Currently, no rate limiting is implemented. Consider implementing rate limiting for production deployments.

---

## Sample Data

Test the API with provided sample data files:

```bash
# Upload sample file
curl -X POST "http://localhost:8100/api/upload" \
  -F "file=@backend/sample-data/synthetic_data_01.csv"

# Use returned file_id for subsequent operations
export FILE_ID="123e4567-e89b-12d3-a456-426614174000"

# Get processed data
curl "http://localhost:8100/api/data/$FILE_ID"

# Get interpolated data for visualization
curl "http://localhost:8100/api/data/$FILE_ID/interpolated?max_points=100"

# Perform analysis
curl -X POST "http://localhost:8100/api/analyze/$FILE_ID"
```

## Development Notes

### Database Storage

- Data is stored in PostgreSQL database
- File metadata and individual measurements are stored separately
- Database managed via Alembic migrations in `backend/alembic/versions/`

### File Storage

- Uploaded files are stored in `./uploads` directory
- Files are renamed with UUID prefix for uniqueness
- Original filenames are preserved in metadata

### Performance Considerations

- Large CSV files are processed in memory (consider streaming for very large files)
- Database queries are optimized with appropriate indexes
- Interpolation is limited by `max_points` parameter to prevent memory issues

### Security Notes

- File uploads are limited to CSV files only
- Filenames are sanitized to prevent directory traversal
- CORS is configured for specified origins only
- Consider adding authentication for production use
