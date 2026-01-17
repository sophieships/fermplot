# Phase 1 Plan: Domain Model Expansion

Purpose: implement the Run/Experiment-centric data model and restructure the
backend to use Runs as the primary anchor for measurements and events.

## Objectives

1) Add Experiment and Run entities (Run is primary; Experiment is optional).
2) Add RunEvent and DataSource for operational context and provenance.
3) Extend Measurement to include absolute timestamps and time source metadata.
4) Migrate existing file-centric data to Run-centric structures.
5) Update API contracts to reference Runs rather than files where appropriate.
6) Implement baseline security controls per `docs/roadmap/SECURITY_BASELINE.md`.

## Inputs (Current State)

- Measurements are linked to UploadedFile only.
- CSV ingestion writes directly to curated measurements.
- API endpoints are file-centric (`/data/{file_id}`).
- Phase 0 docs define domain and time semantics.

## Deliverables

1) ORM Models + Migrations:
   - Experiment (optional parent)
   - Run
   - RunEvent
   - DataSource
   - Measurement updates (ts_utc, time_source, timezone, ts_raw)

2) Backfill and migration plan:
   - Create a Run per existing UploadedFile.
   - Link UploadedFile as DataSource.
   - Populate ts_utc when possible.
   - Legacy measurements with only time_hours should keep ts_utc NULL.

3) API changes:
   - Add run-centric endpoints for data retrieval.
   - Keep file-based endpoints temporarily for compatibility.

4) Documentation:
   - Update Phase 0 docs where needed.
   - Add model overview to architecture roadmap.

5) Security baseline:
   - Auth middleware + dev-friendly modes.
   - Audit log table + mutation logging.
   - Upload hardening (MIME validation, rate limiting).

## Task Breakdown

### A) Data Model Design

- Implement Experiment (optional) and Run models.
- Implement RunEvent with event_type taxonomy.
- Implement DataSource referencing UploadedFile and future integrations.
- Update Measurement model with time fields:
  - ts_utc (required), timezone, time_source, ts_raw.

### B) Migrations and Backfill

- Create migrations for new tables and columns.
- Build backfill script:
  - Create Run from UploadedFile.
  - Attach DataSource to Run.
  - Populate Measurement.run_id from UploadedFile.
  - Leave Measurement.ts_utc NULL when only relative time exists.

### C) API Contract Updates

- Add new endpoints:
  - `GET /runs/{run_id}/data`
  - `GET /runs/{run_id}/events`
  - `GET /runs/{run_id}` (metadata)
- Keep legacy endpoints for file-based lookups.

### D) Ingestion Update (Minimal)

- Update CSV ingestion to create a Run on upload.
- Populate Measurement.run_id and time fields.
- Preserve existing upload response structure for now.

### E) Tests and Docs

- Add tests for new models and endpoints.
- Update API documentation references.

### F) Security Baseline

- Add auth middleware with dev override (`AUTH_MODE=disabled` only in dev).
- Add audit log table and emit events for mutations.
- Add MIME validation and rate limits on upload.

## Checks and Exit Criteria

- Run and DataSource models exist with migrations applied.
- All new measurements are linked to Run.
- ts_utc is required and stored for curated data.
- API provides run-centric data access.
- Backfill migration is documented and reproducible.
- Security baseline controls implemented and documented.

## Outputs and Locations

- Models: `backend/app/models`
- Migrations: `backend/alembic/versions`
- APIs: `backend/app/api/endpoints`
- Docs: `docs/roadmap/ARCHITECTURE_ROADMAP.md`
