# Phase 1 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Data Model

- [ ] Add Experiment model (optional parent).
- [ ] Add Run model (primary anchor).
- [ ] Add RunEvent model with event_type taxonomy.
- [ ] Add DataSource model for provenance.
- [ ] Extend Measurement with time fields (ts_utc, timezone, time_source, ts_raw).

## 2) Migrations and Backfill

- [ ] Create Alembic migrations for new tables/columns.
- [ ] Draft backfill script for UploadedFile -> Run/DataSource.
- [ ] Document rollback/verification steps.

## 3) API Updates

- [ ] Add `GET /runs/{run_id}` endpoint.
- [ ] Add `GET /runs/{run_id}/data` endpoint.
- [ ] Add `GET /runs/{run_id}/events` endpoint.
- [ ] Keep file-based endpoints for compatibility.

## 4) Ingestion Update (Minimal)

- [ ] Create Run at upload time.
- [ ] Link Measurements to Run.
- [ ] Populate ts_utc and time_source per Phase 0 spec.

## 5) Tests and Docs

- [ ] Add model tests for new entities.
- [ ] Add API tests for run-centric endpoints.
- [ ] Update docs to reflect run-centric model.

## Exit Check

- [ ] All curated measurements linked to Run.
- [ ] New endpoints return run-centric data.
- [ ] Backfill plan documented and validated.
