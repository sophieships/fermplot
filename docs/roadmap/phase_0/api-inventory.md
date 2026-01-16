# API Inventory (Phase 0)

Purpose: provide a single source of truth for implemented vs planned endpoints
to prevent frontend/backend drift.

## Backend Implemented (Current)

Base: `/api`

General:
- `GET /` (service status)
- `GET /health` (health check)

Upload and data:
- `POST /upload` (CSV upload and ingestion)
- `GET /data/{file_id}` (raw time-series data)
- `GET /data/{file_id}/interpolated` (interpolated time grid)

Analysis:
- `POST /analyze/{file_id}` (growth/yield/peaks)

Metrics:
- `GET /metrics`
- `GET /metrics/{code}`
- `POST /metrics`
- `PUT /metrics/{code}`
- `DELETE /metrics/{code}`
- `POST /metrics/{code}/review`
- `POST /metrics/resolve`

Settings:
- `GET /settings`
- `GET /settings/{key}`
- `PUT /settings/{key}`
- `GET /settings/timezone/default`

Docs:
- `GET /docs/schema`
- `GET /docs/schema/tables`
- `GET /docs/database`
- `GET /docs/database/{path}`
- `POST /docs/build`

## Frontend Endpoint Usage (Current)

In `frontend/src/lib/api/endpoints`:

Implemented (matches backend):
- Metrics endpoints (list/get/create/update/delete/review/resolve)

Planned/placeholder (no backend implementation yet):
- `/analytics/summary`
- `/analytics/timeseries`
- `/analytics/timeseries/multiple`
- `/analytics/activity`
- `/analytics/compare`
- `/analytics/trends`
- `/analytics/correlations`
- `/analytics/export`
- `/analytics/predictions/{batchId}`

- `/bioprocess/batches` and related batch endpoints
- `/files/*` endpoints (upload, validate, import, templates)
- `/equipment/*` endpoints (list, log usage, maintenance, availability)

Direct fetch usage:
- `/api/data/{file_id}` and `/api/data/{file_id}/interpolated` are used directly
  in the analytics feature (not through the API client).

## Gaps and Actions

Required actions for Phase 0:
- Mark placeholder endpoints as planned in documentation.
- Decide whether to keep placeholder client modules or prune them.
- Align frontend analytics fetches with shared API client where practical.

## Notes

This inventory should be updated whenever endpoints are added or removed.
