# Phase 1 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

**Completed: 2026-01-21** (PR #61 merged)

## 1) Data Model

- [x] Add Experiment model (optional parent).
- [x] Add Run model (primary anchor).
- [x] Add RunEvent model with event_type taxonomy.
- [x] Add DataSource model for provenance.
- [x] Extend Measurement with time fields (ts_utc, timezone, time_source, ts_raw).

## 2) Migrations and Backfill

- [x] Create Alembic migrations for new tables/columns.
- [x] Draft backfill script for UploadedFile -> Run/DataSource.
- [x] Document rollback/verification steps.

## 3) API Updates

- [x] Add `GET /runs/{run_id}` endpoint.
- [x] Add `GET /runs/{run_id}/data` endpoint.
- [x] Add `GET /runs/{run_id}/events` endpoint.
- [x] Keep file-based endpoints for compatibility.

## 4) Ingestion Update (Minimal)

- [x] Create Run at upload time.
- [x] Link Measurements to Run.
- [x] Populate ts_utc and time_source per Phase 0 spec.

## 5) Tests and Docs

- [x] Add model tests for new entities.
- [x] Add API tests for run-centric endpoints.
- [x] Update docs to reflect run-centric model.

## Exit Check

- [x] All curated measurements linked to Run.
- [x] New endpoints return run-centric data.
- [x] Backfill plan documented and validated.
