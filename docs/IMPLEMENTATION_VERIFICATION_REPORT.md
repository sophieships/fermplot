# fermPlot Implementation Verification Report

**Date**: 2026-03-20
**Codebase location**: `~/Documents/GitHub/fermplot-redesign`

## Summary

| Category | Done | Partial | Not Started | Differs |
|---|---:|---:|---:|---:|
| Database Models | 11 | 1 | 3 | 1 |
| API Endpoints | 4 | 1 | 5 | 0 |
| Backend Services | 5 | 2 | 1 | 0 |
| Security | 4 | 2 | 1 | 0 |
| Frontend | 2 | 2 | 1 | 0 |
| Tests | 3 | 1 | 0 | 0 |

## Phase-Level Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 | Partial | Some alignment outcomes landed in code, but placeholder frontend APIs still exist and formal Phase 0 docs were not the implementation vehicle. |
| Phase 1 | Partial | Run/Experiment, RunEvent, DataSource, measurement time provenance, backfill tooling, auth, CORS, MIME validation, and audit logs are implemented; HTTPS/TLS is still missing and rate limiting is incomplete for read/data routes. |
| Phase 2 | Partial | Staged ingestion, job tracking, staging tables, and reprocess API are implemented; deduplication is only per `DataSource`, not per repeated upload/checksum across uploads. |
| Phase 3 | Partial | Metric library expansion, hierarchy, mapping persistence, review endpoint, and seed data exist; qualifier fields, versioning, and unit normalization are still missing. |
| Phase 4 | Partial | Audit groundwork exists and the validate stage performs basic range checks, but there is no `CurationAction` model or curation/audit query API. |
| Phase 5 | Not Started | No bulk multi-run backend or comparison UI was found. |
| Phase 6 | Not Started | No assay ingestion, instrument metadata, equipment linkage, or run export package was found. |
| Phase 7 | Partial | Append-only audit behavior exists at the DB-permissions layer, but RBAC, approval workflows, e-signature hooks, and change-control enforcement are absent. |

## Detailed Findings

### A. Database Models & Schema

1. **Done** — `Experiment` exists with `id`, `name`, `description`, `objective`, `status`, `experiment_metadata`, `created_at`, and `updated_at` in `backend/app/models/domain.py:465-498`. The table is introduced by `backend/alembic/versions/0007_domain_model_expansion.py:1-24`.
2. **Done** — `Run` exists with `experiment_id`, `name`, `description`, `status`, `timezone`, `run_start_ts_utc`, `run_end_ts_utc`, `run_metadata`, `created_at`, and `updated_at` in `backend/app/models/domain.py:501-542`. The lifecycle-style status field and the required time fields from the plan are present.
3. **Partial** — `RunEvent` exists with `run_id`, `event_type`, `event_ts_utc`, `event_ts_raw`, `time_source`, `timezone`, `description`, `event_metadata`, `created_at`, and `created_by` in `backend/app/models/domain.py:545-578`. The API/schema treats `event_type` as a free-form string (`backend/app/schemas/runs.py:83-100`), so the taxonomy is implied rather than enforced. Tests reference `inoculation`, `induction`, `feed_start`, `feed_pulse`, `harvest`, `phase_change`, `sample`, `alarm`, `deviation`, and `note` as supported values (`backend/tests/test_runs_api.py:169-189`).
4. **Done** — `DataSource` exists and links `run_id` to `uploaded_file_id`, with `source_type`, `source_name`, `checksum`, `ingested_at`, and `source_metadata` in `backend/app/models/domain.py:581-612`.
5. **Done** — `Measurement` includes `ts_utc`, `timezone`, `time_source`, and `ts_raw` in `backend/app/models/domain.py:348-370`. The migration is `backend/alembic/versions/0008_measurement_time_fields.py:1-24`.
6. **Done** — `MeasurementRaw` exists as a staging table in `backend/app/models/domain.py:712-760`, created by `backend/alembic/versions/0009_staged_ingestion_pipeline.py:111-151`.
7. **Done** — `MeasurementNormalized` exists as a staging table in `backend/app/models/domain.py:763-834`, created by `backend/alembic/versions/0009_staged_ingestion_pipeline.py:153-214`.
8. **Done** — `IngestionJob` exists in `backend/app/models/domain.py:615-658`, created by `backend/alembic/versions/0009_staged_ingestion_pipeline.py:1-64` and extended with `actor` in `backend/alembic/versions/0010_ingestion_job_actor.py:1-20`.
9. **Done** — `MetricHierarchy` exists as a junction table in `backend/app/models/domain.py:185-210`, added by `backend/alembic/versions/0003_add_metric_library_fields.py:1-24`.
10. **Differs from Plan** — `RunMetric` exists, but it is still keyed to `file_id` (`uploaded_files.id`) rather than `run_id` (`backend/app/models/domain.py:373-423`). That means the table exists, but it remains file-centric instead of fully run-centric.
11. **Done** — `MetricMapping` exists for persisted resolution decisions in `backend/app/models/domain.py:661-709`, with a uniqueness constraint on `(data_source_id, column_name)`.
12. **Done** — `AuditLog` exists in `backend/app/models/domain.py:426-462`. Append-only behavior is enforced in the migration by revoking `UPDATE` and `DELETE` from the application role (`backend/alembic/versions/0006_security_baseline.py:78-84`).
13. **Not Started** — No `CurationAction` model or migration was found under `backend/app/models/` or `backend/alembic/versions/`.
14. **Not Started** — No `DerivedMetrics`/`DerivedMetric` model or migration was found.
15. **Done** — `MeasurementType` includes `alternative_names`, `molar_mass`, `is_timeseries`, `measurement_category`, `is_active`, and `is_reviewed` in `backend/app/models/domain.py:160-175`, added by `backend/alembic/versions/0003_add_metric_library_fields.py:28-48`.
16. **Not Started** — `MeasurementType` does not include `method`, `basis`, `wavelength`, or `assay_type`; no such columns or migrations were found in `backend/app/models/domain.py` or `backend/alembic/versions/`.

### B. API Endpoints

1. **Done** — Run-centric endpoints exist and are registered: `GET /api/runs/{run_id}`, `GET /api/runs/{run_id}/data`, and `GET /api/runs/{run_id}/events` in `backend/app/api/endpoints/runs.py:64-208`, wired in `backend/app/main.py:46-53`.
2. **Partial** — Metrics CRUD exists: `GET /api/metrics`, `GET /api/metrics/{code}`, `POST /api/metrics`, `PUT /api/metrics/{code}`, and `DELETE /api/metrics/{code}` in `backend/app/api/endpoints/metrics.py:159-315`. `DELETE` is a soft delete via `is_active=False` (`backend/app/api/endpoints/metrics.py:303-315`). However, the update path only allowlists a small subset of fields (`display_name`, `measurement_category`, `description`, `unit`, `is_reviewed`, `field_mapping`) in `backend/app/api/endpoints/metrics.py:274-293`, even though the update schema exposes more fields such as `default_unit_id`, `molar_mass`, `is_timeseries`, `alternative_names`, and validation bounds in `backend/app/schemas/metrics.py:96-135`.
3. **Done** — `POST /api/metrics/{code}/review` exists in `backend/app/api/endpoints/metrics.py:318-331`.
4. **Done** — `POST /api/metrics/resolve` exists in `backend/app/api/endpoints/metrics.py:334-372`, and the response schema includes `resolved`, `unresolved`, and `ambiguous` in `backend/app/schemas/metrics.py:188-193`.
5. **Not Started** — No `POST /api/data/bulk` or `POST /api/runs/data/bulk` endpoint was found in the registered routers (`backend/app/main.py:46-53`) or endpoint modules under `backend/app/api/endpoints/`.
6. **Done** — `GET /api/runs/{run_id}/ingestions` and `GET /api/ingestions/{job_id}` exist in `backend/app/api/endpoints/ingestion.py:22-87`.
7. **Not Started** — No curation action endpoints were found.
8. **Not Started** — No audit log query endpoint was found.
9. **Not Started** — No run export endpoint was found.
10. **Not Started** — No assay ingestion endpoints were found.

### C. Backend Services & Pipeline

1. **Done** — `MetricResolver` exists in `backend/app/services/metric_resolver.py:28-119`. It performs exact matching first (`backend/app/services/metric_resolver.py:79-85`), then fuzzy matching via `rapidfuzz.fuzz.ratio` (`backend/app/services/metric_resolver.py:7,63-66,87-106`), and returns ambiguous candidates when multiple matches clear the threshold.
2. **Done** — A staged ingestion pipeline exists in `backend/app/services/ingestion_pipeline.py:26-537`, with the explicit five stages `intake`, `parse`, `normalize`, `validate`, and `curate` executed in order at `backend/app/services/ingestion_pipeline.py:78-84`.
3. **Partial** — Reprocessing a `DataSource` is idempotent because `reprocess()` deletes prior curated/normalized/raw rows and reuses confirmed mappings (`backend/app/services/ingestion_pipeline.py:433-537`). Duplicate short-circuiting in `run()` only checks for an existing completed job on the same `data_source_id` (`backend/app/services/ingestion_pipeline.py:58-66,539-549`). `upload_file()` always creates a new `DataSource` before running the pipeline (`backend/app/api/endpoints/upload.py:295-317`), so uploading the same file twice still creates duplicate run/data-source records.
4. **Done** — Absolute timestamps are preserved. `CSVProcessor.process_file()` stores `ts_raw` and `ts_utc` for timestamp-based rows (`backend/app/core/csv_processor.py:128-146`) and carries them forward into curated measurements via the pipeline (`backend/app/services/ingestion_pipeline.py:266-281,401-419`). The internal `del m2['timestamp']` at `backend/app/core/csv_processor.py:155` removes only a temporary helper key, not the preserved absolute timestamp fields.
5. **Done** — Upload creates a `Run` and `DataSource`, not just an `UploadedFile` (`backend/app/api/endpoints/upload.py:275-317`).
6. **Not Started** — No unit conversion service was found. The pipeline assigns a `unit_id` from the header/default unit but does not convert values (`backend/app/services/ingestion_pipeline.py:228-235,266-281`).
7. **Partial** — There is a validation step, but it only applies min/max range checks from `MeasurementType.valid_range_min/max` (`backend/app/services/ingestion_pipeline.py:293-343`). No rate-of-change, sensor-freeze, warm-up artifact, or broader plausibility rules were found.
8. **Done** — Seed data for common bioprocess metrics exists in `backend/app/db/seeds/metrics.py:3-142`, and the runner is exercised by tests in `backend/tests/test_seed_runner.py:18-162`.

### D. Security

1. **Partial** — Authentication middleware/dependencies exist in `backend/app/core/auth.py:15-132`. Functional modes are `api_key` and `disabled` (development only) (`backend/app/core/auth.py:23-35,64-97,119-132`). `jwt` is declared but not implemented and returns HTTP 501 (`backend/app/core/auth.py:98-102`).
2. **Partial** — Rate limiting uses `slowapi` (`backend/app/main.py:8-22`, `backend/app/core/rate_limit.py:18-23`). Limits are applied to upload and mutating routes, for example `POST /api/upload` (`backend/app/api/endpoints/upload.py:189-190`), metric write endpoints (`backend/app/api/endpoints/metrics.py:208,260,304,319`), and `POST /api/runs/{run_id}/events` (`backend/app/api/endpoints/runs.py:211-213`). No `DATA_LIMIT` decorators were found on read/data endpoints such as `backend/app/api/endpoints/data.py`.
3. **Done** — Production CORS is restricted to explicit methods/headers in `backend/app/main.py:27-44`; permissive `["*"]` behavior is limited to `ENV=development`.
4. **Done** — Upload validates MIME type with `python-magic` in `backend/app/api/endpoints/upload.py:13,43-54,219`. The endpoint still also checks `.csv` extension (`backend/app/api/endpoints/upload.py:208-209`), but it is not extension-only anymore.
5. **Done** — Query parameter bounds exist for `max_points` on both file-based and run-based data retrieval (`backend/app/api/endpoints/data.py:135-140`, `backend/app/api/endpoints/runs.py:90-96`), capped at `10_000`.
6. **Done** — Database credentials are externalized via `.env.prod`/environment variables in `docker-compose.prod.yml:9-16,58-64`; plaintext credentials are not hardcoded in the compose file itself.
7. **Not Started** — Nginx is configured only for HTTP on port 80 (`docker/nginx/nginx.conf:44-70`, `docker/nginx/nginx.conf.template:44-70`). No TLS listener, cert paths, or HTTPS termination config was found.

### E. Frontend

1. **Not Started** — No comparison/multi-run feature implementation was found. There is no `frontend/src/features/comparison/`, no `/analytics/compare` route, and no “Compare Selected” action in the runs selection toolbar (`frontend/src/features/runs/components/selection-toolbar.tsx:1-85`).
2. **Partial** — A real metrics/data-library feature exists under `frontend/src/features/data-library/`, including the metrics page UI in `frontend/src/features/data-library/components/metrics-page.tsx:30-171` and route `frontend/src/app/(dashboard)/data-library/metrics/page.tsx`. However, the top-level data-library landing page is still a “Coming Soon” shell (`frontend/src/features/data-library/data-library-view.tsx:6-17`).
3. **Partial** — Placeholder frontend endpoints still exist that do not match backend routers. `frontend/src/lib/api/endpoints/analytics.ts:1-160` explicitly marks itself as placeholder and references missing routes such as `/analytics/summary`, `/analytics/timeseries`, `/analytics/activity`, `/analytics/compare`, `/analytics/trends`, `/analytics/correlations`, `/analytics/export`, and `/analytics/predictions/{batchId}`. `frontend/src/lib/api/endpoints/bioprocess.ts:1-106` references an entirely absent `/bioprocess/batches` family. `frontend/src/lib/api/endpoints/equipment.ts:1-137` references an entirely absent `/equipment` family. Backend router registration remains limited to upload, data, runs, analysis, docs, metrics, settings, and ingestion in `backend/app/main.py:46-53`.
4. **Done** — The specific files called out in the plan are no longer bypassing the typed client. `use-bioprocess-data.ts` uses `apiClient.get()` (`frontend/src/features/analytics/hooks/use-bioprocess-data.ts:44-57`), `file-upload.tsx` uses `apiClient.get()` and `apiClient.upload()` (`frontend/src/features/upload/components/file-upload.tsx:39-49,81-95`), and `use-analysis.ts` uses `apiClient.post()` (`frontend/src/features/analytics/hooks/use-analysis.ts:47-58`). A repo-wide search only surfaced `fetch()` inside the shared API client implementation.
5. **Done** — The upload UI displays ambiguous metric-resolution warnings. `ResolutionStatusDisplay` renders ambiguous selections and candidate lists in `frontend/src/features/upload/components/file-upload.tsx:310-354`.

### F. Alembic Migration History

1. `0001_initial_baseline.py` — Initial baseline revision (no-op). Source: `backend/alembic/versions/0001_initial_baseline.py:1-20`.
2. `0002_minimal_core_schema.py` — Minimal core schema for bioprocess measurements. Source: `backend/alembic/versions/0002_minimal_core_schema.py:1-24`.
3. `0003_add_metric_library_fields.py` — Add metric library fields and tables. Source: `backend/alembic/versions/0003_add_metric_library_fields.py:1-24`.
4. `0004_add_analysis_role.py` — Add `analysis_role` column to `measurement_types`. Source: `backend/alembic/versions/0004_add_analysis_role.py:1-24`.
5. `0005_add_system_settings.py` — Add `system_settings` table for application configuration. Source: `backend/alembic/versions/0005_add_system_settings.py:1-24`.
6. `0006_security_baseline.py` — Add `audit_logs` table and create `fermplot_app` role. Source: `backend/alembic/versions/0006_security_baseline.py:1-24`.
7. `0007_domain_model_expansion.py` — Add `Experiment` and `Run` tables for run-centric architecture. Source: `backend/alembic/versions/0007_domain_model_expansion.py:1-24`.
8. `0007b_run_events_data_sources.py` — Add `RunEvent` and `DataSource` tables. Source: `backend/alembic/versions/0007b_run_events_data_sources.py:1-24`.
9. `0008_measurement_time_fields.py` — Add time provenance fields to `measurements`. Source: `backend/alembic/versions/0008_measurement_time_fields.py:1-24`.
10. `0009_staged_ingestion_pipeline.py` — Add staged ingestion pipeline tables. Source: `backend/alembic/versions/0009_staged_ingestion_pipeline.py:1-24`.
11. `0010_ingestion_job_actor.py` — Add `actor` column to `ingestion_jobs`. Source: `backend/alembic/versions/0010_ingestion_job_actor.py:1-20`.

### G. Tests

1. **Done** — There are tests for Run/Experiment models and run-centric endpoints. Examples: `backend/tests/test_domain_models.py:16-123`, `backend/tests/test_runs_api.py:94-240`, and backfill coverage in `backend/tests/test_backfill_runs.py:13-75`.
2. **Done** — There are dedicated tests for `MetricResolver` in `backend/tests/test_metric_resolver.py:1-155`.
3. **Done** — There are tests for the ingestion pipeline and ingestion APIs in `backend/tests/test_ingestion_pipeline.py:1-230`, `backend/tests/test_integration_pipeline.py:31-220`, and `backend/tests/test_ingestion_api.py:1-48`.
4. **Partial** — Test coverage looks materially better than the master plan implies, but there is no current coverage report in-repo proving the target percentages from the planning docs. The repository contains roughly 20 backend test files and 17 frontend test files, and backend test dependencies include `pytest-cov` (`backend/requirements.test.txt:4`), but no generated coverage artifact or enforced threshold was found in the checked-in code.

## Key Discrepancies

- The master plan says Phases 2 and 3 are likely “not started,” but the codebase already contains a real staged ingestion pipeline (`backend/app/services/ingestion_pipeline.py`) plus metric governance groundwork (`MetricHierarchy`, `RunMetric`, `MetricMapping`, review API, seed metrics).
- The plan’s “direct fetch bypasses API client” warning is stale for the named files: the current implementations use `apiClient` rather than raw `fetch()`.
- `RunMetric` exists, but it is still attached to `UploadedFile` via `file_id` rather than to `Run` via `run_id`, so the implementation differs from the run-centric direction of the plan.
- Read/data rate limiting is not fully implemented even though the security baseline expects upload and data endpoint throttling.
- HTTPS/TLS remains missing despite the Phase 1 security plan calling for termination/configuration.
- `MetricUpdate` advertises more editable fields than the endpoint actually applies, so the API surface is ahead of the implementation.

## Recommendations

- Finish the Phase 1 security tail: add HTTPS/TLS termination, apply `DATA_LIMIT` to read/data endpoints, and decide whether JWT support is truly needed now or should be removed from the advertised auth modes until implemented.
- Complete the Phase 3 data contract: add metric qualifier fields (`method`, `basis`, `wavelength`, `assay_type`) and either implement unit normalization or explicitly mark normalized values as source-unit only.
- Tighten run-centric consistency: move `RunMetric` to `run_id`, and consider enforcing a `RunEvent` taxonomy with an enum or validation layer.
- Improve upload idempotency across repeated uploads by deduplicating on checksum before creating a new `Run`/`DataSource`.
- Either delete or implement the placeholder frontend `analytics`, `bioprocess`, and `equipment` endpoint clients so the frontend no longer advertises APIs the backend does not serve.
