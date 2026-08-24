# FermPlot API Documentation

RESTful API for bioprocess data upload, processing, and analysis.

## Base URL

- **Development**: `http://localhost:8100`
- **Production**: Depends on deployment configuration

## Authentication

Most `/api/*` endpoints require an authenticated principal resolved by `require_auth`
(`backend/app/core/auth.py:196`). The resolved principal is a `Principal` model
(`backend/app/schemas/auth.py`) representing either a user or a service principal and
is used for audit attribution on writes.

The following routes are currently public (no `require_auth` dependency):

- `GET /` and `GET /health` — service status
- `GET /api/metrics`, `GET /api/metrics/{code}`, `GET /api/metrics/{code}/history` —
  read-only access to the canonical metric library
- `POST /api/metrics/resolve` — column-header resolution, used by the frontend upload
  flow to preview column mapping before the authenticated upload call
- `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/auth/refresh` — the
  session endpoints; they authenticate a credential rather than requiring one

All other `/api/*` routes, and every mutating (`POST`/`PUT`/`DELETE`) route, require
authentication.

### Credentials

Authentication is API-key based. The key may be supplied via either header:

- `X-API-Key: <api-key>` — dedicated header
- `Authorization: Bearer <api-key>` — Bearer-style header

Either header resolves to a service principal (see `_extract_api_key` in
`backend/app/core/auth.py`).

When `AUTH_MODE=jwt`, credentials are a signed session token instead: the
`fermplot_access` cookie, or `Authorization: Bearer <token>` for clients that cannot
hold cookies. The token's subject resolves to that user's platform roles and workspace
memberships. On a route that requires authentication, a missing, expired, tampered,
wrong-type, or unknown-subject token returns `401` with `WWW-Authenticate: Bearer`; a
deactivated account returns `401 Principal deactivated`. On a route whose
authentication is optional, an untrusted token degrades to the anonymous principal
instead, while a deactivated account is still refused.

`POST /api/auth/login` issues those tokens. It sets two `httpOnly` cookies:
`fermplot_access` at `Path=/` with the access TTL, and `fermplot_refresh` at
`Path=/api/auth` with the refresh TTL, so the long-lived credential is not
attached to every ordinary API call. Both are `SameSite=Lax`, and `Secure`
whenever `ENV` is not `development`.

### Session cookies and CSRF

Because the browser credential is a cookie, the unsafe auth methods —
`POST /api/auth/login`, `/api/auth/logout`, and `/api/auth/refresh` — also check
where the request came from. `Origin` (falling back to `Referer`) must match
either this deployment's own origin or one of `ALLOWED_ORIGINS`; anything else is
`403 {"code": "untrusted_origin"}`, including the opaque `Origin: null` a
sandboxed frame sends. A request that declares no origin at all is allowed: that
is an API client holding a Bearer token, which carries no ambient cookie a
foreign site could ride on.

CORS is additionally configured via the `ALLOWED_ORIGINS` environment variable
(see `backend/app/main.py`).

Unauthenticated requests to protected routes return `401`:

```json
{ "detail": "Missing API key" }
```

## Rate Limiting

Rate limiting is provided by `slowapi` (`backend/app/core/rate_limit.py`) keyed on the
client IP (first entry of `X-Forwarded-For` when set, otherwise the remote address).
Each constant is overridable via an environment variable:

| Env var | Default | Intended for |
| --- | --- | --- |
| `RATE_LIMIT_UPLOAD` | `5/minute` | CSV uploads (`POST /api/upload`) |
| `RATE_LIMIT_DATA` | `100/minute` | Read endpoints across `/api/data`, `/api/runs`, `/api/experiments`, `/api/metrics`, `/api/units`, `/api/settings`, `/api/audit-logs`, `/api/docs/*`, `/api/ingestions`, `/api/activity`, and `/api/users` |
| `RATE_LIMIT_WRITE` | `30/minute` | Mutating writes on metrics, units, settings, run events, accounts and memberships under `/api/users`, `POST /api/ingestions/{id}/reprocess`, and `POST /api/docs/build` |
| `RATE_LIMIT_AUTH` | `60/minute` | Auth introspection (`GET /api/auth/me`), plus `/api/auth/logout` and `/api/auth/refresh` |
| `RATE_LIMIT_LOGIN` | `10/minute` | Password sign-in (`POST /api/auth/login`) and invite acceptance (`POST /api/auth/accept-invite`) |
| `RATE_LIMIT_ACCESS_REQUEST` | `5/minute` | The public sign-up form (`POST /api/auth/request-access`) |
| `RATE_LIMIT_QUERY` | `20/minute` | Expensive query endpoints — `POST /api/analyze/{file_id}` and `POST /api/metrics/resolve` |
| `RATE_LIMIT_VERIFY` | `2/minute` | Audit log hash-chain verification (`GET /api/audit-logs/verify`) |

For the authoritative per-route mapping, grep `@limiter.limit` under
`backend/app/api/endpoints/`.

When a limit is exceeded the API returns `429` with a `Retry-After: 60` header:

```json
{ "detail": "Rate limit exceeded", "limit": "5 per 1 minute" }
```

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
- `401` - Unauthenticated
- `404` - Not Found
- `413` - Payload too large (uploads)
- `429` - Rate limit exceeded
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

**Form fields (optional):**

- `run_id` — attach this upload to an existing run. When omitted, a new run is created.
- `force_reprocess` — reprocess an existing matching checksum in the target run.
- `timezone` — IANA timezone (e.g. `America/New_York`) for data without explicit tz info.

**Response Model**: `FileUploadResponse`

```json
{
  "file_id": "string",
  "data_source_id": "string",
  "run_id": "string",
  "filename": "string",
  "status": "string",
  "rows_processed": 0,
  "columns_detected": ["string"],
  "time_ranges": {
    "variable_name": [0.0, 100.0]
  },
  "resolution_status": null,
  "skipped_measurements": [],
  "warnings": [],
  "job_id": "string",
  "is_duplicate": false
}
```

`is_duplicate` is `true` when the upload's checksum matches an existing data source
attached to the target run. In that case the server short-circuits and returns the
existing IDs without re-ingesting (unless `force_reprocess=true`).

**Example:**

```bash
curl -X POST "http://localhost:8100/api/upload" \
  -H "X-API-Key: <api-key>" \
  -F "file=@sample-data/synthetic_data_01.csv"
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
  "job_attempt": 1,
  "last_error_at": null,
  "last_error_type": null,
  "last_error_message": null,
  "started_at": "2026-01-26T00:00:00Z",
  "completed_at": "2026-01-26T00:00:05Z",
  "created_at": "2026-01-26T00:00:00Z",
  "updated_at": "2026-01-26T00:00:05Z"
}
```

### `POST /api/ingestions/{data_source_id}/reprocess`

Trigger reprocessing of a data source through the full pipeline. Reprocessing
preserves immutable historical raw rows by creating a fresh ingestion job and
fresh raw, normalized, and curated rows while preserving confirmed metric
mappings.

**Parameters:**

- `data_source_id` (path, required): UUID of the data source

**Response Model**: `IngestionJobDetail` (same as above)

If the retained source file is missing, the endpoint returns `404` with a
structured detail payload:

```json
{
  "code": "source_file_missing",
  "data_source_id": "string",
  "message": "Retained source file is missing",
  "file_path": "string"
}
```

**Example:**

```bash
curl -X POST "http://localhost:8100/api/ingestions/{data_source_id}/reprocess" \
  -H "X-API-Key: <api-key>"
```

---

## Additional Endpoint Families

The sections above cover the core upload → data → analyze flow. The live API also
includes the following families, all served under the `/api` prefix. Routes are
authenticated unless explicitly marked **public** (see the [Authentication](#authentication)
section for the full list of public routes).

For the authoritative list (with handler names and auth status per route), see
[`docs/api-inventory.md`](../../docs/api-inventory.md). For request/response schemas
with interactive examples, use the auto-generated Swagger UI at `http://localhost:8100/docs`
while the server is running.

### Runs

Run-centric views of ingested data and the events timeline.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/runs` | List runs with filtering and pagination |
| `POST` | `/api/runs/compare` | Sparse multi-run comparison payload |
| `GET` | `/api/runs/{run_id}` | Run detail record |
| `PATCH` | `/api/runs/{run_id}` | Rename, edit, or restore a run (workspace scientist) |
| `DELETE` | `/api/runs/{run_id}` | Archive a run (workspace admin) |
| `GET` | `/api/runs/{run_id}/data` | Run time-series with optional downsampling |
| `GET` | `/api/runs/{run_id}/export` | Streamed ZIP bundle of everything held for the run |
| `GET` | `/api/runs/{run_id}/events` | Persisted run events |
| `POST` | `/api/runs/{run_id}/events` | Create a run event (writes an audit log entry) |
| `GET` | `/api/runs/{run_id}/phases` | Explicit process phase intervals |
| `POST` | `/api/runs/{run_id}/phases` | Create a process phase interval |
| `PUT` | `/api/runs/{run_id}/phases/{phase_id}` | Update a process phase interval |
| `GET` | `/api/runs/{run_id}/samples` | Samples collected for a run |
| `GET` | `/api/runs/{run_id}/assay-results` | Offline assay results for a run |

`PATCH /api/runs/{run_id}` accepts any of `name`, `description`, and `status`, and
requires at least one. `status` accepts `draft`, `running`, and `completed` — never
`archived`, because archiving is `DELETE`. `DELETE /api/runs/{run_id}` is a soft
archive: it sets `status` to `archived`, returns `204`, and is idempotent. Archived
runs disappear from `GET /api/runs` and `GET /api/runs/facets` unless the request
passes `status=archived`, and stay readable through run detail, run data, and run
comparison. Restore one with `PATCH {"status": "completed"}`. Both routes write an
`audit_logs` row under target type `run` whenever the state actually changes; a
request that changes nothing writes none.

`GET /api/runs/{run_id}/data` accepts `max_points` (`10` to `10000`, default
`1000`) and `quality` (comma-separated `good`, `suspect`, `bad`) query parameters.
Its response includes a run-level `unified_time` array plus sparse per-variable
`times` and `values` arrays. Pair `times[index]` with `values[index]`; do not assume
every variable has a value for every `unified_time` entry. The source-backed details
are locked in [`docs/contracts/run-data.md`](../../docs/contracts/run-data.md).

`GET /api/runs/{run_id}/export` streams a ZIP (`RATE_LIMIT_DATA`, no downsampling)
containing `manifest.json`, `run.json`, `curation_actions.json`, `timeseries.csv`,
`assays.csv`, `events.csv`, `phases.csv`, `sources/*`, and — for a workspace admin
only — `audit.jsonl`. `include=` selects components from
`timeseries,assays,metadata,events,phases,sources,audit`; an unknown or empty
component is `422`. Anything a component cannot supply (a purged source file, the
admin-gated audit rows) is recorded in `manifest.json` with a reason. Every CSV cell
is rendered through `app/services/csv_safety.py`, which prefixes a cell a spreadsheet
would read as a formula with an apostrophe.

`POST /api/runs/compare` accepts a JSON body with `run_ids`, optional `metrics`,
`alignment` (`relative` or `absolute`), `max_points_per_series` (`10` to `10000`,
default `1000`), and optional `quality` values (`good`, `suspect`, `bad`). It returns
persisted numeric measurements as sparse per-run/per-metric series. Relative alignment
uses `time_hours`; absolute alignment exposes persisted `ts_utc` values and emits
warnings when points only have relative time. The endpoint does not interpolate, convert
units, compute statistical comparability, or synthesize missing measurements. The
contract and sample payloads are in
[`docs/contracts/run-comparison.md`](../../docs/contracts/run-comparison.md).

Process phases are explicit run intervals with `phase_type`, optional start/end event
anchors, optional absolute timestamps, optional relative time bounds, description, and
metadata. They are not inferred from measurement data or run events.

### Activity

Server-side daily counts for the dashboard's activity chart.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/activity` | Runs created and ingestion jobs started per UTC day |

`GET /api/activity` accepts `since` and `until` as inclusive ISO-8601 instants. `until`
defaults to now and `since` to midnight UTC 14 days back (counting today); a bound with
no offset is read as UTC, and a window wider than 366 days is `422`. The response is
`{"since", "until", "days"}` where `days` holds one `{"day", "runs", "ingestions"}` row
for every UTC calendar day from `since` to `until` inclusive, zero-filled, so a caller
plots it without knowing which days had activity. A partial day at either end counts only
the rows inside the bounds.

Both counts come from a `GROUP BY` per source, not from a page of rows: bucketing
`GET /api/runs` and `GET /api/ingestions` responses client-side clipped a busy day at the
200-row page cap and starved older days of a newest-first page. Archived runs are excluded,
matching `GET /api/runs` and `GET /api/runs/facets`.

### Samples and Assay Results

Read-only offline sample and assay result surfaces.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/runs/{run_id}/samples` | List samples with time/source provenance |
| `GET` | `/api/samples/{sample_id}` | Sample detail record |
| `GET` | `/api/runs/{run_id}/assay-results` | List assay results, optionally filtered by sample, metric, or quality |
| `GET` | `/api/samples/{sample_id}/assay-results` | List assay results for one sample |

Assay results identify metrics through `measurement_type_id`, `metric_code`, and
`measurement_type_version`. If an assay result is later materialized into the curated
`Measurement` read surface, `measurement_id` preserves that lineage. Sample phase is
currently exposed as `phase_label`; a durable phase foreign key belongs with the
`ProcessPhase` model work.

### Experiments

Read-only view of the experiments runs are grouped under. Creating an experiment and
assigning runs to one are not implemented.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/experiments` | List workspace experiments, newest first, with their run counts |
| `GET` | `/api/experiments/{experiment_id}` | Experiment detail record |

The list accepts `limit` (`1` to `200`, default `50`), `offset`, `status` (`active` or
`archived`; anything else is a `422`), and `search` (case-insensitive substring of name or
description). `run_count` counts only the runs in the same workspace that `GET /api/runs`
would list for that experiment, so archived runs are excluded — the count and the
`/api/runs?experiment_id=` page it is rendered next to always agree.

### Metrics

Canonical metric library, including versioning and CSV column resolution.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/metrics` | **Public.** List metrics with filtering and pagination |
| `GET` | `/api/metrics/{code}` | **Public.** Single metric with its sub-metrics |
| `GET` | `/api/metrics/{code}/history` | **Public.** Metric revision history |
| `GET` | `/api/metric-types/{id}/quality-rules` | List ingestion quality-rule config for a metric type |
| `PUT` | `/api/metric-types/{id}/quality-rules` | Replace quality-rule config, audit-log the change, and create a metric revision |
| `POST` | `/api/metrics` | Create a metric (generates its code) |
| `PUT` | `/api/metrics/{code}` | Update metric fields and sub-metric relationships |
| `DELETE` | `/api/metrics/{code}` | Soft-delete by marking inactive |
| `POST` | `/api/metrics/{code}/review` | Mark metric as reviewed |
| `POST` | `/api/metrics/resolve` | **Public.** Resolve CSV column headers to canonical metrics |

Quality-rule entries use `{rule, params, severity}`. Semantic params are
validated at write time: `impossible` requires at least one hard bound,
`spike.window` and `flatline.min_consecutive` must be positive integers,
`spike.threshold_sigma` must be positive, `flatline.epsilon` and
`warmup.duration_hours` must be non-negative, and `range` does not accept custom
params. Every rule rejects unsupported param keys and non-finite (`NaN`/`inf`)
numeric bounds, returning a `422` so typos and malformed configs are caught at
write time instead of surprising ingestion. An empty list preserves the legacy
range-only validation behavior through the default `range` rule.

### Analysis Runs

Persisted growth, yield, productivity, and peak analysis executions.

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/api/analyze/{file_id}` | Compatibility wrapper; runs analysis and returns the legacy response plus `analysis_run_id` |
| `POST` | `/api/analysis-runs` | Run and persist analysis for a `run_id` or uploaded `file_id` |
| `GET` | `/api/analysis-runs` | List persisted analysis runs |
| `GET` | `/api/analysis-runs/{analysis_run_id}` | Fetch one analysis run with nested results |
| `GET` | `/api/runs/{run_id}/derived-metrics` | List latest materialized derived metrics with freshness state |
| `POST` | `/api/runs/{run_id}/derived-metrics/recompute` | Recompute run analysis and append derived metric versions |

Analysis runs store method version, request parameters, input query, input measurement
ids, quality filter, selected variables, structured warnings, and
scalar/series/window outputs. Analysis excludes `bad` measurements by default unless
callers explicitly include them in the quality filter.

Derived metrics reuse the analysis-run stack and store append-only run-scoped
materializations keyed by result type, source variable, method version, and
version. Omitted quality filters use the same default for reads and recomputes:
`good,suspect`. List and recompute responses include
`requested_quality_filter`; each metric includes `computed_quality_filter` so
clients can distinguish the requested freshness context from the materialized
artifact context. Legacy rows predating quality-filter capture store a `NULL`
`quality_filter` (its `computed_quality_filter` is `null`); because that null
never equals a requested filter, such rows are intentionally hidden from every
filtered latest read rather than surfacing under an unrelated filter, and so do
not appear in list responses. Recompute any affected run to materialize a
current, filter-tagged version. Concurrent
recomputes allocate versions under a PostgreSQL advisory transaction lock and
retry once on uniqueness collisions. Recompute materialization is audit-logged
with run id, analysis run id, derived metric ids, method version, quality
filter, lineage hash, and count.

Each row carries a `unit` describing its own value, composed by the server from the
parent analysis run's `selected_variables` snapshot: a growth rate is `1/h` whatever
the biomass unit is, productivity is the product unit per hour, and a yield is the
product unit over the substrate unit. It is `null` whenever `value_numeric` is `null`
— a series-only result type such as `peaks`, and a scalar the calculation could not
produce — and for a composed unit whose run recorded no unit for one of its roles.
Clients must not infer a unit from the source variable. The warnings one metric's computation raised
travel with the row inside `value_json.warnings`; the analysis run's own warnings stay
on the run.

Each row carries a lineage hash computed from the curated `Measurement` inputs
used by the analysis. Reads compare that stored hash with current curated
measurements for the requested quality filter and return `stale: true` when
upstream curation, remaps, or reprocessing have changed the inputs. Run data and
comparison endpoints continue to read sparse curated `Measurement` rows
directly; cached derived metrics are not part of those public time-series
contracts.

### Units

Measurement units and unit conversion.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/units` | List units |
| `GET` | `/api/units/{unit_id}` | Unit detail with conversion info |
| `PUT` | `/api/units/{unit_id}` | Update a unit |

### Settings

System settings exposed through the API for frontend configuration.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/settings` | List settings |
| `GET` | `/api/settings/{key}` | Read a single setting |
| `PUT` | `/api/settings/{key}` | Update a setting |
| `GET` | `/api/settings/timezone/default` | Convenience endpoint for the upload flow |

### Audit Logs

Tamper-evident audit trail with a hash chain. The rolling baseline creates the
partitioned audit log table, hash-chain functions, and chain-head row.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/audit-logs` | List audit log entries with filtering |
| `GET` | `/api/audit-logs/verify` | Verify the hash-chain integrity of the log |

### Documentation & Schema

Live database schema introspection and hosted Sphinx docs build.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/docs/schema` | Introspect the live database schema |
| `GET` | `/api/docs/schema/tables` | Table row counts and column counts |
| `GET` | `/api/docs/database` | Serve built Sphinx database docs (or fallback HTML) |
| `GET` | `/api/docs/database/{path:path}` | Serve Sphinx asset files with path-safety checks |
| `POST` | `/api/docs/build` | Trigger a `sphinx-build` run and return the output |

### Auth

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/auth/me` | Return the resolved `Principal` for the current request |
| `POST` | `/api/auth/login` | Verify `{email, password}`, set both session cookies, return the `Principal` |
| `POST` | `/api/auth/logout` | Clear both session cookies; `204` whether or not a session existed |
| `POST` | `/api/auth/refresh` | Rotate both tokens from `fermplot_refresh` and return the refreshed `Principal` |

`POST /api/auth/login` and `POST /api/auth/refresh` only work under
`AUTH_MODE=jwt`; in any other mode they answer
`503 {"code": "session_login_unavailable"}` rather than minting cookies nothing
would read. `POST /api/auth/logout` has no such gate — clearing cookies is
harmless in every mode, and refusing it would leave a client unable to discard a
session it already holds.

**Signing out clears the browser's cookies; it does not revoke the tokens.**
There is no server-side session store (GitHub issue #510), so any copy of the
access token an attacker already holds stays valid for its TTL — 15 minutes by
default — and a copy of the refresh token for up to 14 days. To cut off an
account immediately, use `PATCH /api/users/{user_id}` with `is_active: false`:
principal resolution re-reads `is_active` on every request, so the next one is
refused whatever token it carries.

Sign-in refusals are a single generic `401 {"code": "invalid_credentials"}` for a
wrong password, an unknown email, and a deactivated account alike — the endpoint
runs the same password verification either way, so neither the body nor the
timing distinguishes them. `POST /api/auth/login` carries its own
`RATE_LIMIT_LOGIN` budget rather than the shared auth one.

Refresh rotates: each call issues a new access *and* refresh token. Reuse
detection is **not** implemented — without a persisted token store a rotated-away
refresh token stays valid until its own expiry (GitHub issue #510). Any refusal
answers `401 {"code": "invalid_refresh_token"}` and clears both cookies, so a
client with a dead session redirects instead of looping.

All three refuse a cross-origin browser request with
`403 {"code": "untrusted_origin"}`, as do the `/api/users` routes. See "Session
cookies and CSRF" above.

### Users

Platform-admin-only account management. Every route requires the platform
`admin` role **regardless of `WORKSPACE_ENFORCEMENT_ENABLED`**, and no response
ever carries `password_hash`.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/users` | List accounts with their platform roles and workspace memberships |
| `POST` | `/api/users` | Create `{email, display_name, password, platform_roles}`; `409 email_already_exists` on a duplicate |
| `PATCH` | `/api/users/{user_id}` | Set `display_name`, `is_active`, or a new `password` |
| `POST` | `/api/users/{user_id}/memberships` | Grant or re-role `{workspace_id, role}` |
| `DELETE` | `/api/users/{user_id}/memberships/{workspace_id}` | Revoke by deactivating the membership row |

Membership revocation deactivates rather than deletes: principal resolution
already filters on `is_active`, and the row is what a later "who could see this
workspace, when" question reads. Re-granting reuses the same row.

The first administrator on an empty production database comes from the operator
command `python -m app.db.bootstrap_admin`, not from these routes — there is no
one to authenticate as yet. It refuses to grant administrator access on a
database that already holds accounts unless `--force-add` is passed — including
when the address given matches an existing ordinary account — and it never
rewrites an existing password. Re-running it for an account that is already an
administrator writes nothing.

### Additional Data Endpoint

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/data/normalized` | Query normalized measurements across runs |

---

## v0.1 Happy Path

The release-readiness path is:

1. Upload a CSV with `POST /api/upload`.
2. Ingestion writes immutable raw rows, normalized rows, and curated
   `Measurement` rows.
3. Review or confirm metric mappings through the metric-mapping endpoints.
4. Curate values, quality, notes, or remaps through `/api/curation/*`.
5. Run file/run analysis through `/api/analyze/{file_id}` or `/api/analysis-runs`.
6. Compare curated run measurements through `POST /api/runs/compare`.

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

Upload operation result. Source: `backend/app/schemas/bioprocess.py`.

```json
{
  "file_id": "string",                 // UUID of the uploaded file (nullable on dedup short-circuit)
  "data_source_id": "string",          // UUID of the DataSource record
  "run_id": "string",                  // UUID of the run this upload is attached to
  "filename": "string",                // Original filename
  "status": "string",                  // Processing status
  "rows_processed": 0,                 // Number of data rows processed
  "columns_detected": ["string"],      // Original CSV columns
  "time_ranges": {                     // Time range for each variable
    "variable_name": [0.0, 100.0]      // [min_time, max_time]
  },
  "resolution_status": null,           // Optional column→metric resolution status
  "skipped_measurements": [],          // Columns skipped during ingestion
  "warnings": [],                      // Non-fatal warnings
  "job_id": "string",                  // UUID of the ingestion pipeline job (nullable)
  "is_duplicate": false                // True when checksum matched an existing data source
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

See the [Rate Limiting](#rate-limiting) section above for the current `slowapi`-based
configuration. Exceeded limits return `429` with a `Retry-After` header of 60 seconds.

---

## Sample Data

Test the API with provided sample data files. These examples omit the auth header for
brevity; supply one (e.g. `-H "X-API-Key: <api-key>"`) on every `/api/*` call
or you will receive a `401`.

```bash
# Upload sample file
curl -X POST "http://localhost:8100/api/upload" \
  -H "X-API-Key: <api-key>" \
  -F "file=@backend/sample-data/synthetic_data_01.csv"

# Use returned file_id for subsequent operations
export FILE_ID="123e4567-e89b-12d3-a456-426614174000"

# Get processed data
curl -H "X-API-Key: <api-key>" \
  "http://localhost:8100/api/data/$FILE_ID"

# Get interpolated data for visualization
curl -H "X-API-Key: <api-key>" \
  "http://localhost:8100/api/data/$FILE_ID/interpolated?max_points=100"

# Perform analysis
curl -X POST -H "X-API-Key: <api-key>" \
  "http://localhost:8100/api/analyze/$FILE_ID"
```

## Development Notes

### Database Storage

- Data is stored in PostgreSQL database
- File metadata and individual measurements are stored separately
- Database managed via the v0.1 Alembic baseline in `backend/alembic/versions/`

### File Storage

- Uploaded files are persisted (not deleted after ingestion) and their location is
  recorded on `uploaded_files.file_path`.
- The upload root is configurable via the `UPLOAD_STORAGE_DIR` env var. When unset it
  defaults to `backend/storage/uploads/` (resolved at `backend/app/api/endpoints/upload.py:49-64`).
- Each data source gets its own subdirectory under the upload root, and source files
  keep their sanitized original filename inside that per-data-source directory.

### Performance Considerations

- Large CSV files are processed in memory (consider streaming for very large files)
- Database queries are optimized with appropriate indexes
- Interpolation is limited by `max_points` parameter to prevent memory issues

### Security Notes

- File uploads are limited to CSV files and additionally gated by libmagic MIME sniffing
  (`backend/app/api/endpoints/upload.py::_validate_mime_type`).
- Filenames are sanitized to prevent directory traversal.
- CORS is configured for specified origins only via `ALLOWED_ORIGINS`.
- Authentication is required on all `/api/*` routes; see the [Authentication](#authentication) section.
- Write operations emit audit log entries with a tamper-evident hash chain.
