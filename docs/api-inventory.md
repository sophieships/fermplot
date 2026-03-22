# API Inventory

Source of truth for implemented and planned API surfaces as of 2026-03-22. This inventory was compiled by scanning:

- `backend/app/main.py`
- `backend/app/api/endpoints/*.py`
- `frontend/src/lib/api/endpoints/*.ts`
- direct frontend `apiClient` usage under `frontend/src/features/`

Status terms used in this document:

- `production`: backed by a real implemented backend route.
- `placeholder`: frontend-only planned surface with no matching backend route.
- `real logic`: handler performs database access, file IO, schema inspection, or computation. No backend route in this inventory is a pure stub.

## Backend Routes

| Method | Path | Handler | Auth | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/` | `read_root` | none | production, real logic | Service status message. |
| `GET` | `/health` | `health_check` | none | production, real logic | Checks database connectivity before reporting healthy. |
| `POST` | `/api/upload` | `upload_file` | required | production, real logic | Validates CSV upload, persists upload/run/data source records, and starts ingestion pipeline. |
| `GET` | `/api/data/{file_id}` | `get_file_data` | required | production, real logic | Loads raw time-series data and metadata for one uploaded file. |
| `GET` | `/api/data/{file_id}/interpolated` | `get_interpolated_data` | required | production, real logic | Interpolates file data onto a common time grid with NumPy. |
| `GET` | `/api/runs` | `list_runs` | required | production, real logic | Lists runs with filtering and pagination. |
| `GET` | `/api/runs/{run_id}` | `get_run` | required | production, real logic | Returns a run detail record. |
| `GET` | `/api/runs/{run_id}/data` | `get_run_data` | required | production, real logic | Returns run-centric time-series data with optional downsampling. |
| `GET` | `/api/runs/{run_id}/events` | `get_run_events` | required | production, real logic | Lists persisted run events. |
| `POST` | `/api/runs/{run_id}/events` | `create_run_event` | required | production, real logic | Creates a run event and audit log entry. |
| `POST` | `/api/analyze/{file_id}` | `analyze_data` | required | production, real logic | Computes growth, yield, and peak analyses from stored measurements. Contains TODOs for variable selection and validation, but is implemented. |
| `GET` | `/api/metrics` | `list_metrics` | none | production, real logic | Lists metrics with filtering and pagination from the database. |
| `GET` | `/api/metrics/{code}` | `get_metric` | none | production, real logic | Loads a single metric and its sub-metrics. |
| `POST` | `/api/metrics` | `create_metric` | required | production, real logic | Creates a metric, generates its code, and persists sub-metric relationships. |
| `PUT` | `/api/metrics/{code}` | `update_metric` | required | production, real logic | Updates metric fields and sub-metric relationships. |
| `DELETE` | `/api/metrics/{code}` | `delete_metric` | required | production, real logic | Soft-deletes a metric by marking it inactive. |
| `POST` | `/api/metrics/{code}/review` | `review_metric` | required | production, real logic | Marks a metric as reviewed. |
| `POST` | `/api/metrics/resolve` | `resolve_metrics` | none | production, real logic | Resolves CSV column names to canonical metrics via `MetricResolver`. |
| `GET` | `/api/settings/{key}` | `get_setting` | required | production, real logic | Loads a system setting from the database. |
| `GET` | `/api/settings` | `list_settings` | required | production, real logic | Lists all system settings. |
| `PUT` | `/api/settings/{key}` | `update_setting` | required | production, real logic | Updates a system setting. |
| `GET` | `/api/settings/timezone/default` | `get_default_timezone` | required | production, real logic | Convenience endpoint for the upload flow. |
| `GET` | `/api/runs/{run_id}/ingestions` | `list_run_ingestions` | required | production, real logic | Lists ingestion jobs for a run through `DataSource` records. |
| `GET` | `/api/ingestions/{job_id}` | `get_ingestion_job` | required | production, real logic | Returns full ingestion job status. |
| `POST` | `/api/ingestions/{data_source_id}/reprocess` | `reprocess_data_source` | required | production, real logic | Triggers full data-source reprocessing through `IngestionPipeline`. |
| `GET` | `/api/docs/schema` | `get_database_schema` | required | production, real logic | Introspects the live database schema. |
| `GET` | `/api/docs/schema/tables` | `get_table_summary` | required | production, real logic | Returns table row counts and column counts. |
| `GET` | `/api/docs/database` | `get_database_docs` | required | production, real logic | Serves built Sphinx database docs or a fallback HTML page. |
| `GET` | `/api/docs/database/` | `get_database_docs` | required | production, real logic | Alias of `/api/docs/database`. |
| `GET` | `/api/docs/database/{path:path}` | `get_database_docs_assets` | required | production, real logic | Serves built Sphinx asset files with path-safety checks. |
| `POST` | `/api/docs/build` | `build_documentation` | required | production, real logic | Runs `sphinx-build` and returns build output. |

## Frontend Endpoint Modules

| Module | Classification | Backend match | Barrel export | Notes |
| --- | --- | --- | --- | --- |
| `frontend/src/lib/api/endpoints/metrics.ts` | production | yes | yes | Fully backed by `/api/metrics*` routes. |
| `frontend/src/lib/api/endpoints/analytics.ts` | placeholder, explicitly non-production | no | no | No `/api/analytics*` backend routes exist. |
| `frontend/src/lib/api/endpoints/bioprocess.ts` | placeholder, explicitly non-production | no | no | No `/api/bioprocess*` backend routes exist. |
| `frontend/src/lib/api/endpoints/equipment.ts` | placeholder, explicitly non-production | no | no | No `/api/equipment*` backend routes exist. |

All frontend endpoint paths below are relative to `apiClient`, which defaults to the `/api` base path.

### `metrics.ts`

| Client method | Effective path | Backend match | Status | Notes |
| --- | --- | --- | --- | --- |
| `list` | `GET /api/metrics` | `GET /api/metrics` | production | Exact route match. |
| `get` | `GET /api/metrics/{code}` | `GET /api/metrics/{code}` | production | Exact route match. |
| `create` | `POST /api/metrics` | `POST /api/metrics` | production | Exact route match. |
| `update` | `PUT /api/metrics/{code}` | `PUT /api/metrics/{code}` | production | Exact route match. |
| `delete` | `DELETE /api/metrics/{code}` | `DELETE /api/metrics/{code}` | production | Exact route match. |
| `review` | `POST /api/metrics/{code}/review` | `POST /api/metrics/{code}/review` | production | Exact route match. |
| `resolve` | `POST /api/metrics/resolve` | `POST /api/metrics/resolve` | production | Exact route match. |

### `analytics.ts`

| Client method | Effective path | Backend match | Status | Notes |
| --- | --- | --- | --- | --- |
| `getSummaryMetrics` | `GET /api/analytics/summary` | none | placeholder | No analytics router exists in the backend. |
| `getTimeSeries` | `GET /api/analytics/timeseries` | none | placeholder | No analytics router exists in the backend. |
| `getMultipleTimeSeries` | `POST /api/analytics/timeseries/multiple` | none | placeholder | No analytics router exists in the backend. |
| `getRecentActivity` | `GET /api/analytics/activity` | none | placeholder | No analytics router exists in the backend. |
| `getBatchComparison` | `POST /api/analytics/compare` | none | placeholder | No analytics router exists in the backend. |
| `getTrendAnalysis` | `GET /api/analytics/trends` | none | placeholder | No analytics router exists in the backend. |
| `getCorrelations` | `GET /api/analytics/correlations` | none | placeholder | No analytics router exists in the backend. |
| `exportReport` | `POST /api/analytics/export` | none | placeholder | No analytics router exists in the backend. |
| `getPredictions` | `GET /api/analytics/predictions/{batchId}` | none | placeholder | No analytics router exists in the backend. |

### `bioprocess.ts`

| Client method | Effective path | Backend match | Status | Notes |
| --- | --- | --- | --- | --- |
| `list` | `GET /api/bioprocess/batches` | none | placeholder | No bioprocess router exists in the backend. |
| `get` | `GET /api/bioprocess/batches/{id}` | none | placeholder | No bioprocess router exists in the backend. |
| `create` | `POST /api/bioprocess/batches` | none | placeholder | No bioprocess router exists in the backend. |
| `update` | `PATCH /api/bioprocess/batches/{id}` | none | placeholder | No bioprocess router exists in the backend. |
| `delete` | `DELETE /api/bioprocess/batches/{id}` | none | placeholder | No bioprocess router exists in the backend. |
| `summary` | `GET /api/bioprocess/batches/{id}/summary` | none | placeholder | No bioprocess router exists in the backend. |
| `export` | `GET /api/bioprocess/batches/{id}/export` | none | placeholder | No bioprocess router exists in the backend. |
| `listAll` | `GET /api/bioprocess/batches/all` | none | placeholder | No bioprocess router exists in the backend. |
| `startMeasurement` | `POST /api/bioprocess/batches/{batchId}/measurements/start` | none | placeholder | No bioprocess router exists in the backend. |
| `stopMeasurement` | `POST /api/bioprocess/batches/{batchId}/measurements/stop` | none | placeholder | No bioprocess router exists in the backend. |

### `equipment.ts`

| Client method | Effective path | Backend match | Status | Notes |
| --- | --- | --- | --- | --- |
| `list` | `GET /api/equipment` | none | placeholder | No equipment router exists in the backend. |
| `get` | `GET /api/equipment/{id}` | none | placeholder | No equipment router exists in the backend. |
| `create` | `POST /api/equipment` | none | placeholder | No equipment router exists in the backend. |
| `update` | `PATCH /api/equipment/{id}` | none | placeholder | No equipment router exists in the backend. |
| `delete` | `DELETE /api/equipment/{id}` | none | placeholder | No equipment router exists in the backend. |
| `updateStatus` | `PATCH /api/equipment/{id}/status` | none | placeholder | No equipment router exists in the backend. |
| `logUsage` | `POST /api/equipment/usage` | none | placeholder | No equipment router exists in the backend. |
| `endUsage` | `PATCH /api/equipment/usage/{usageLogId}/end` | none | placeholder | No equipment router exists in the backend. |
| `getUsageHistory` | `GET /api/equipment/{equipmentId}/usage` | none | placeholder | No equipment router exists in the backend. |
| `addCalibration` | `POST /api/equipment/{equipmentId}/calibration` | none | placeholder | No equipment router exists in the backend. |
| `getMaintenanceSchedule` | `GET /api/equipment/maintenance/schedule` | none | placeholder | No equipment router exists in the backend. |
| `completeMaintenance` | `POST /api/equipment/{equipmentId}/maintenance/complete` | none | placeholder | No equipment router exists in the backend. |
| `checkAvailability` | `POST /api/equipment/availability` | none | placeholder | No equipment router exists in the backend. |
| `getStatistics` | `GET /api/equipment/{equipmentId}/statistics` | none | placeholder | No equipment router exists in the backend. |

## Direct Frontend API Usage Outside Endpoint Modules

These production backend surfaces are used directly through `apiClient` today and do not yet have dedicated endpoint modules:

| Frontend file | Effective path | Backend match | Notes |
| --- | --- | --- | --- |
| `frontend/src/features/upload/components/file-upload.tsx` | `GET /api/settings/timezone/default` | `GET /api/settings/timezone/default` | Fetches the default upload timezone. |
| `frontend/src/features/upload/components/file-upload.tsx` | `POST /api/upload` | `POST /api/upload` | Upload flow uses `apiClient.upload(...)` directly. |
| `frontend/src/features/analytics/hooks/use-bioprocess-data.ts` | `GET /api/data/{file_id}` | `GET /api/data/{file_id}` | Loads raw file data directly. |
| `frontend/src/features/analytics/hooks/use-bioprocess-data.ts` | `GET /api/data/{file_id}/interpolated` | `GET /api/data/{file_id}/interpolated` | Loads interpolated file data directly. |
| `frontend/src/features/analytics/hooks/use-analysis.ts` | `POST /api/analyze/{file_id}` | `POST /api/analyze/{file_id}` | Triggers backend analysis directly. |

No dedicated frontend endpoint modules currently exist for:

- upload
- data
- runs
- analysis
- settings
- ingestion
- docs

## Barrel Export Gate

`frontend/src/lib/api/index.ts` should only re-export production endpoint clients. After this cleanup:

- `metricsAPI` and its DTO types are exported from the barrel.
- `analyticsAPI`, `bioprocessAPI`, and `equipmentAPI` are intentionally not re-exported.
- retained placeholder modules carry a file-level non-production warning.
