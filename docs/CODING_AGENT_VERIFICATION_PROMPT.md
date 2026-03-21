# Coding Agent Task: fermPlot Implementation Verification

## Context

You are auditing the fermPlot codebase to determine what has actually been implemented vs. what was only planned. The file `docs/FERMPLOT_MASTER_PLAN.md` contains a comprehensive inventory of every proposed feature, organized by phase. Your job is to check the codebase against that plan and produce a structured report.

**Important**: Do NOT modify any code. This is a read-only audit. Your output is a verification report.

## Instructions

Read `docs/FERMPLOT_MASTER_PLAN.md` first — particularly Section 8 ("Implementation Status Summary") which lists the key things to verify. Then systematically check the codebase using the checklist below.

For each item, report one of:
- **Done** — fully implemented and functional
- **Partial** — some code exists but incomplete (describe what's missing)
- **Not Started** — no implementation found
- **Differs from Plan** — implemented but differently than specified (describe how)

## Verification Checklist

### A. Database Models & Schema

Check `backend/app/models/` (likely `domain.py` or similar) and `backend/alembic/versions/` for migrations.

1. Does an `Experiment` model exist? What fields does it have?
2. Does a `Run` model exist? What fields does it have? Does it have lifecycle status (draft/running/completed/archived)? Does it have `run_start_ts_utc`, `timezone`?
3. Does a `RunEvent` model exist? What fields/event types does it support?
4. Does a `DataSource` model exist? Does it link Run to UploadedFile with checksum?
5. Does the `Measurement` model have `ts_utc`, `timezone`, `time_source`, `ts_raw` fields?
6. Does a `MeasurementRaw` model exist (staging table)?
7. Does a `MeasurementNormalized` model exist (staging table)?
8. Does an `IngestionJob` model exist?
9. Does a `MetricHierarchy` junction table exist?
10. Does a `RunMetric` table exist (scalar/non-timeseries metrics)?
11. Does a `MetricMapping` table exist (persisted resolution decisions)?
12. Does an `AuditLog` model exist? Is it append-only?
13. Does a `CurationAction` model exist?
14. Does a `DerivedMetrics` model exist?
15. Does `MeasurementType` have these fields: `alternative_names`, `molar_mass`, `is_timeseries`, `measurement_category`, `is_active`, `is_reviewed`?
16. Does `MeasurementType` have metric qualifier fields: `method`, `basis`, `wavelength`, `assay_type`?

### B. API Endpoints

Check `backend/app/api/endpoints/` and `backend/app/main.py` for router registration.

1. Run-centric endpoints: `GET /runs/{run_id}`, `GET /runs/{run_id}/data`, `GET /runs/{run_id}/events` — do they exist and return data?
2. Metrics CRUD: `GET /metrics`, `GET /metrics/{code}`, `POST /metrics`, `PUT /metrics/{code}`, `DELETE /metrics/{code}` — do they exist? Does DELETE soft-delete?
3. Metric review: `POST /metrics/{code}/review` — does it exist?
4. Metric resolution: `POST /metrics/resolve` — does it exist? Does the response include `resolved`, `unresolved`, and `ambiguous` fields?
5. Bulk data endpoint: `POST /runs/data/bulk` or `POST /api/data/bulk` — does it exist?
6. Ingestion job status: `GET /runs/{run_id}/ingestions`, `GET /ingestions/{job_id}` — do they exist?
7. Curation action endpoints — do they exist?
8. Audit log query endpoint — does it exist?
9. Run export endpoint — does it exist?
10. Assay ingestion endpoints — do they exist?

### C. Backend Services & Pipeline

Check `backend/app/services/`, `backend/app/core/`.

1. Does `MetricResolver` exist? Does it support exact match → fuzzy match → ambiguous candidates? Does it use `rapidfuzz`?
2. Is there a staged ingestion pipeline (intake → parse → normalize → validate → curate)? Or is ingestion still a single-pass CSV processor?
3. Is ingestion idempotent (reprocessing the same file doesn't create duplicates)?
4. Does the CSV processor preserve absolute timestamps, or does it still delete them (`del m2['timestamp']`)?
5. Does upload create a Run and DataSource, or does it only create an UploadedFile?
6. Is there a unit conversion service?
7. Is there a data quality rules engine (rate-of-change, sensor freeze, warm-up artifacts)?
8. Is there seed data for common bioprocess metrics?

### D. Security

Check `backend/app/core/auth.py` (or similar), `backend/app/main.py`, `docker-compose.prod.yml`.

1. Is there authentication middleware? What mode(s) does it support (API key, JWT, disabled)?
2. Is there rate limiting? What library (slowapi or other)?
3. Are CORS settings restricted in production, or still `allow_methods=["*"]`?
4. Does upload validate MIME type (not just file extension)?
5. Are there query parameter bounds on `max_points` and similar?
6. Are database credentials still hardcoded in `docker-compose.prod.yml`, or externalized?
7. Is there TLS/HTTPS configuration (nginx config, certs)?

### E. Frontend

Check `frontend/src/features/`, `frontend/src/lib/api/`.

1. Is there a comparison/multi-run feature? Check for `frontend/src/features/comparison/` or similar.
2. Is there a metrics/data-library page? Check for `frontend/src/features/data-library/` or similar.
3. Are there still placeholder API endpoints in `frontend/src/lib/api/endpoints/` that don't exist on the backend? List them.
4. Are there still direct `fetch()` calls bypassing the typed API client? Check `use-bioprocess-data.ts`, `file-upload.tsx`, `use-analysis.ts`.
5. Does the upload UI show warnings for ambiguous metric resolutions?

### F. Alembic Migrations

Check `backend/alembic/versions/` — list all migration files with their descriptions/messages. This gives a clear picture of what schema changes have actually been applied.

### G. Tests

Check `backend/tests/` and `frontend/` test directories.

1. Are there tests for Run/Experiment models and endpoints?
2. Are there tests for MetricResolver?
3. Are there tests for the ingestion pipeline?
4. What's the approximate test coverage situation?

## Output Format

Produce your report as a markdown file saved to `docs/IMPLEMENTATION_VERIFICATION_REPORT.md` with this structure:

```markdown
# fermPlot Implementation Verification Report

**Date**: [today's date]
**Codebase location**: [repo path]

## Summary

| Category | Done | Partial | Not Started | Differs |
|---|---|---|---|---|
| Database Models | X | X | X | X |
| API Endpoints | X | X | X | X |
| Backend Services | X | X | X | X |
| Security | X | X | X | X |
| Frontend | X | X | X | X |
| Tests | X | X | X | X |

## Phase-Level Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 | ... | ... |
| Phase 1 | ... | ... |
| ... | ... | ... |

## Detailed Findings

### A. Database Models & Schema
[Answer each numbered question with status and evidence]

### B. API Endpoints
[Answer each numbered question with status and evidence]

[...etc for all sections...]

## Alembic Migration History
[List all migrations found]

## Key Discrepancies
[List anything that contradicts what the planning docs claim]

## Recommendations
[Any observations about code quality, gaps, or risks worth noting]
```

Be thorough but concise. Cite specific file paths and line numbers as evidence. If a model exists but is missing fields the plan calls for, list exactly which fields are present vs. missing.
