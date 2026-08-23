# API Inventory

This is a current-state orientation document, not a replacement for source inspection. For a live route scan, run:

```bash
bash scripts/discover.sh api
```

When the backend is running, the generated OpenAPI docs are available at `/docs` and `/redoc`.

## Status Terms

- `implemented`: backed by a FastAPI route in `backend/app/api/endpoints/`.
- `frontend-backed`: used by a promoted frontend API client or feature flow.
- `planned/unavailable`: frontend-only surface with no matching backend route. Planned pages are hidden from navigation by default and do not have API clients.

## Backend Route Families

| Family | Representative routes | Status | Notes |
| --- | --- | --- | --- |
| Service health | `GET /`, `GET /health` | implemented | `/health` checks database connectivity. |
| Auth | `GET /api/auth/me`, `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/auth/refresh` | implemented, partially frontend-backed | `/auth/me` is API-key principal introspection. Under `AUTH_MODE=jwt` the same principal resolves from a `fermplot_access` session cookie or a Bearer token, and `/auth/login` is what issues it: it verifies `{email, password}`, sets `fermplot_access` (`Path=/`) and `fermplot_refresh` (`Path=/api/auth`) as httpOnly `SameSite=Lax` cookies — `Secure` outside development — and returns the same `Principal` body `/auth/me` does. Every sign-in refusal is one generic `401 invalid_credentials`. `/auth/refresh` rotates both tokens against a persisted `user_sessions` family: only the family's current refresh token is honoured, and a rotated-away token presented again revokes the whole family (the current token dies with it). `/auth/logout` clears both cookies, revokes the family its refresh cookie names, and returns 204 in every mode. Every unsafe method on every router rejects a cross-origin browser request with `403 untrusted_origin` (`TrustedOriginMiddleware`); `/auth/login` and `/auth/refresh` also answer `503 session_login_unavailable` outside `AUTH_MODE=jwt`. Access tokens stay stateless for their 15-minute TTL — `PATCH /api/users/{id}` with `is_active: false` is what cuts an account off at once (and revokes its sessions). |
| Upload | `POST /api/upload` | implemented, frontend-backed | CSV upload with MIME validation, durable storage, run attach/create, checksum deduplication, optional reprocess, timezone handling, ingestion, and audit logging. |
| File data | `GET /api/data/{file_id}`, `GET /api/data/{file_id}/interpolated`, `GET /api/data/normalized` | implemented | Backend-only; no frontend client calls these. Normalized data exposes quality, validation flags, and metric-version lineage. |
| Analysis | `POST /api/analyze/{file_id}`, `POST /api/analysis-runs`, `GET /api/analysis-runs`, `GET /api/analysis-runs/{analysis_run_id}`, `GET /api/runs/{run_id}/derived-metrics`, `POST /api/runs/{run_id}/derived-metrics/recompute` | implemented, frontend-backed | Computes growth, yield, productivity, and peak analyses from stored measurements. Analysis-run APIs persist inputs, parameters, quality filters, structured warnings, selected variables, method version, and result payloads, and the list route filters by `file_id` and/or `run_id`; run derived-metric APIs materialize latest scalar/structured outputs with lineage-hash freshness, explicit requested/computed quality filters, serialized version allocation, and recompute audit logging. Every derived-metric row carries a `unit` labelling its own value, composed server-side (a growth rate is `1/h` whatever the biomass unit is; productivity and yield are composed from the units the parent analysis run recorded for their roles; null whenever `value_numeric` is null, and for a composed unit missing one of its role units), plus the warnings its computation raised under `value_json.warnings`. `/api/analyze/{file_id}` remains a compatibility wrapper. |
| Experiments | `GET /api/experiments`, `GET /api/experiments/{experiment_id}` | implemented, frontend-backed | Read-only experiment grouping. Both routes are workspace-scoped and carry each experiment's workspace-local `run_count`; the list filters by `status` and a name/description `search`. Run detail links its experiment here, and `/runs?experiment_id=` lists that experiment's runs. Creating experiments and assigning runs to them is not implemented (#185). |
| Runs | `GET /api/runs`, `GET /api/runs/facets`, `POST /api/runs/compare`, `GET /api/runs/{run_id}`, `PATCH /api/runs/{run_id}`, `DELETE /api/runs/{run_id}`, `GET /api/runs/{run_id}/data`, `GET /api/runs/{run_id}/export`, `GET/POST /api/runs/{run_id}/events`, `GET/POST/PUT /api/runs/{run_id}/phases` | implemented, partially frontend-backed | Run list/detail/data/events are live. `PATCH` (workspace scientist) renames a run, edits its description, and sets any status except `archived`, which is how an archived run is restored; `DELETE` (workspace admin) archives it by setting `status = 'archived'` and is idempotent. Both write `audit_logs` rows under target type `run` whenever state actually changes — a no-op PATCH and a repeat DELETE write none. Archived runs are excluded from `GET /api/runs` and `GET /api/runs/facets` unless `status=archived` is requested, and stay readable through run detail, run data, run export, and run comparison. No frontend client for rename/archive yet (#474). Process phases expose explicit run intervals anchored by events, timestamps, or relative time. Run data uses the sparse per-variable contract in `docs/contracts/run-data.md`. Run comparison uses the sparse backend contract in `docs/contracts/run-comparison.md` and metric identity from `MeasurementType.code`; it does not consume cached derived metrics in v0.2. `/export` streams a ZIP (`manifest.json`, `run.json`, `curation_actions.json`, `timeseries.csv` at full resolution, `assays.csv`, `events.csv`, `phases.csv`, `sources/*`, and `audit.jsonl` for workspace admins) selected by `include=`; unknown components are `422`. Every exported CSV cell is rendered through `app/services/csv_safety.py`, which prefixes anything a spreadsheet would read as a formula. |
| Samples and assay results | `GET /api/runs/{run_id}/samples`, `GET /api/samples/{sample_id}`, `GET /api/runs/{run_id}/assay-results`, `GET /api/samples/{sample_id}/assay-results` | implemented, frontend-backed | Read-only sample/offline assay surfaces. Samples capture run linkage, sample identity, time/source provenance, optional event anchor, and phase label. Assay results link to sample, run, `MeasurementType`, unit, metric version, and optional curated `Measurement` materialization. |
| Ingestion jobs | `GET /api/ingestions`, `GET /api/runs/{run_id}/ingestions`, `GET /api/ingestions/{job_id}`, `POST /api/ingestions/{data_source_id}/reprocess` | implemented, frontend-backed | Reprocesses durable source files through the ingestion pipeline. The workspace-wide list is paginated and filterable by `since` and `status`; each job carries its run context plus the source filename while the data source still references an uploaded file. |
| Metrics | `GET/POST /api/metrics`, `GET/PUT/DELETE /api/metrics/{code}`, `GET /api/metrics/{code}/history`, `GET/PUT /api/metric-types/{id}/quality-rules`, `POST /api/metrics/{code}/review`, `POST /api/metrics/resolve` | implemented, frontend-backed | Metric identity uses stable codes plus qualifier fields. History uses `MetricRevision`. Quality-rule configuration is semantically validated per `MeasurementType` and drives ingestion-time validation flags. |
| Metric mapping review | `GET /api/runs/{run_id}/metric-mappings`, `GET /api/data-sources/{data_source_id}/metric-mappings`, `PATCH /api/metric-mappings/{mapping_id}`, `POST /api/metric-mappings/{mapping_id}/confirm` | implemented | Backend-only review surface for persisted `MetricMapping` rows. Responses include original column, current metric identity, unit, resolver method/confidence/candidates, confirmation state, source data context, and data-source details. Manual updates select existing `MeasurementType.code` and `Unit` identities; confirmed mappings are preserved by data-source reprocess. |
| Units | `GET /api/units`, `GET/PUT /api/units/{unit_id}` | implemented | Unit reads and conversion metadata updates. |
| Settings | `GET /api/settings`, `GET/PUT /api/settings/{key}`, `GET /api/settings/timezone/default` | implemented, frontend-backed | Upload uses default timezone lookup. |
| Audit | `GET /api/audit-logs`, `GET /api/audit-logs/verify` | implemented | Admin-only audit listing/export and hash-chain verification. |
| Curation | `POST /api/curation/measurements/mark-invalid`, `POST /api/curation/measurements/mark-suspect`, `POST /api/curation/measurements/restore-quality`, `POST /api/curation/measurements/deviation-note`, `POST /api/curation/measurements/{measurement_id}/edit-value`, `POST /api/curation/metric-mappings/{mapping_id}/remap`, `POST /api/curation/data-sources/{data_source_id}/columns/remap-metric`, `POST /api/curation/actions/{action_id}/reverse`, `GET /api/runs/{run_id}/curation-actions` | implemented | Service-backed curation endpoints for curated `Measurement` corrections and metric remaps. All mutations go through `CorrectionService`; remap actions update `MetricMapping` and use data-source reprocess; audit-log listing remains separate. |
| Users | `GET /api/users`, `POST /api/users`, `PATCH /api/users/{user_id}`, `POST /api/users/{user_id}/memberships`, `DELETE /api/users/{user_id}/memberships/{workspace_id}` | implemented | Platform-admin account management: list, create with a password, set `display_name`/`is_active`/password, and grant or revoke workspace membership. The router's platform-admin check is unconditional — it does not wait for `WORKSPACE_ENFORCEMENT_ENABLED` — and `UserRead` lists its fields explicitly so `password_hash` cannot reach a response. Revoking a membership deactivates the row rather than deleting it; re-granting reuses it. Duplicate email is a clean `409`. Every write here stages an `audit_logs` row (target `user`, global) in the same transaction; setting a password or deactivating also revokes the account's refresh-token families. The first administrator on an empty production database comes from `python -m app.db.bootstrap_admin`, not from here. |
| Docs | `GET /api/docs/schema`, `GET /api/docs/schema/tables`, `GET /api/docs/database`, `POST /api/docs/build` | implemented | Database schema/docs inspection and Sphinx build routes. |

## Frontend API Clients

| Module | Barrel export | Backend-backed? | Notes |
| --- | --- | --- | --- |
| `frontend/src/lib/api/endpoints/analysis.ts` | yes | yes | Analysis-run create/list/detail plus run derived-metric reads and recompute. Dashboard activity and usage read through it. |
| `frontend/src/lib/api/endpoints/auth.ts` | no | yes | Used directly where current-principal data is needed. |
| `frontend/src/lib/api/endpoints/runs.ts` | yes | yes | Runs list/detail/data/events and sparse run comparison. |
| `frontend/src/lib/api/endpoints/experiments.ts` | yes | yes | Experiment list/detail reads for run-detail links, the runs experiment filter, and group headers. |
| `frontend/src/lib/api/endpoints/metrics.ts` | yes | yes | Metric library CRUD, review, history, and resolution. |
| `frontend/src/lib/api/endpoints/curation.ts` | yes | yes | Curation actions for measurement quality, notes, value edits, remaps, and reversals. |
| `frontend/src/lib/api/endpoints/ingestions.ts` | yes | yes | Ingestion-job list clients behind the dashboard's recent-activity and usage panels. |
| `frontend/src/lib/api/endpoints/metric-mappings.ts` | yes | yes | Mapping review list/update/confirm clients. |
| `frontend/src/lib/api/endpoints/samples.ts` | yes | yes | Sample and assay-result reads and single-record writes for the run detail data and assays tabs. |

## Direct Frontend API Usage

Some implemented backend routes are still called directly through the shared `apiClient` instead of a dedicated endpoint module:

- Upload flow: `GET /api/settings/timezone/default`, `POST /api/upload`

## Planned/Unavailable Frontend Surfaces

- Projects, equipment, reports, and team have direct Coming Soon pages. They are hidden from promoted navigation unless `NEXT_PUBLIC_SHOW_PLANNED_SURFACES=true`.
- There are no placeholder API clients in `frontend/src/lib/api/endpoints/`; add backend routes before adding clients for planned surfaces.

## Known Gaps

- Advanced analysis workflows remain outside the current sparse run-comparison scope.
- Static inventories can drift; route-level claims should be checked against `backend/app/main.py`, `backend/app/api/endpoints/`, and `bash scripts/discover.sh api`.
