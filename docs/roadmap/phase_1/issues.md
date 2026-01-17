# Phase 1 Issues (Linear-Ready)

Purpose: break Phase 1 into assignable issues with clear scope and acceptance
criteria.

## P1-01: Add Run and Experiment Models

Summary:
- Introduce Run as the primary data anchor and Experiment as optional parent.

Scope:
- Add ORM models and migrations for Experiment and Run.
- Include required metadata fields per Phase 0 domain contract.

Deliverables:
- Updated models and Alembic migration.

Acceptance:
- Run and Experiment tables exist with required fields.
- Run has a lifecycle status and start/end timestamps.

Dependencies:
- Phase 0 domain contract finalized.

## P1-02: Add RunEvent and DataSource Models

Summary:
- Capture operational events and provenance.

Scope:
- Add RunEvent (event_type, ts_utc, notes).
- Add DataSource linked to UploadedFile and Run.

Deliverables:
- Updated models and Alembic migration.

Acceptance:
- RunEvent and DataSource tables exist.
- DataSource references UploadedFile with checksum metadata.

Dependencies:
- P1-01.

## P1-03: Extend Measurement Time Fields

Summary:
- Add absolute time fields to curated measurements.

Scope:
- Add ts_utc, timezone, time_source, ts_raw to Measurement.
- Update measurement schema and model docs.

Deliverables:
- Migration and updated model.

Acceptance:
- New fields exist and are populated for new ingestions.

Dependencies:
- Phase 0 time model spec.

## P1-04: Backfill Existing Data to Runs

Summary:
- Migrate UploadedFile-centric data to Run-centric structure.

Scope:
- Create a script or migration to:
  - Create a Run per UploadedFile.
  - Link UploadedFile as DataSource.
  - Link Measurements to Run.

Deliverables:
- Backfill script with verification steps.

Acceptance:
- Existing measurements are linked to Runs.
- DataSource records exist for legacy uploads.

Dependencies:
- P1-01, P1-02, P1-03.

## P1-05: Run-Centric API Endpoints

Summary:
- Add API endpoints for Run metadata and data retrieval.

Scope:
- `GET /runs/{run_id}`
- `GET /runs/{run_id}/data`
- `GET /runs/{run_id}/events`
- Maintain file-based endpoints for backward compatibility.

Deliverables:
- New API routes and schema updates.

Acceptance:
- Run endpoints return data equivalent to file endpoints.

Dependencies:
- P1-01, P1-02, P1-03.

## P1-06: Update Ingestion to Create Runs

Summary:
- Modify upload flow to create a Run and DataSource.

Scope:
- On CSV upload, create Run + DataSource.
- Store ts_utc and time_source per spec.

Deliverables:
- Updated ingestion logic.

Acceptance:
- New uploads produce Run, DataSource, and linked Measurements.

Dependencies:
- P1-01, P1-02, P1-03.

## P1-07: Tests and Documentation

Summary:
- Add tests and update docs for Phase 1 changes.

Scope:
- Tests for new models and endpoints.
- Update roadmap docs to reflect run-centric model.

Deliverables:
- Test coverage and documentation updates.

Acceptance:
- Tests pass and docs align with new API.

Dependencies:
- P1-05, P1-06.
