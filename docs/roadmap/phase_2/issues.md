# Phase 2 Issues (Linear-Ready)

## P2-01: Add Staging Tables

Summary:
- Introduce MeasurementRaw and MeasurementNormalized tables.
- Add MetricMapping for persisted resolution history.

Scope:
- Define schemas with lineage to Run and DataSource.
- Include raw timestamps and normalized values.

Acceptance:
- Staging tables and MetricMapping exist with migrations.
- Lineage fields are present.

Dependencies:
- Phase 1 Run/DataSource models.

## P2-02: Add IngestionJob Tracking

Summary:
- Track ingestion steps and status.

Scope:
- Add IngestionJob table.
- Define status transitions and error fields.

Acceptance:
- Jobs are created per upload and progress through steps.

Dependencies:
- P2-01.

## P2-03: Refactor CSV Ingestion to Staged Pipeline

Summary:
- Convert ingestion to raw -> normalized -> curated flow.

Scope:
- Write raw data to MeasurementRaw.
- Resolve metrics and units into MeasurementNormalized.
- Persist metric mapping decisions for replayability.
- Defer unit conversion until Phase 3 (store raw values + unit references).
- Curate final Measurements with lineage pointers.

Acceptance:
- New uploads populate all stages.

Dependencies:
- P2-01, P2-02.

## P2-04: Idempotent Reprocessing

Summary:
- Enable safe replay of ingestion.

Scope:
- Add reprocess endpoint or CLI.
- Prevent duplicates on reruns.

Acceptance:
- Same input produces identical outputs without duplication.

Dependencies:
- P2-03.

## P2-05: Pipeline Status APIs

Summary:
- Expose job status and ingestion history.

Scope:
- `GET /runs/{run_id}/ingestions`
- `GET /ingestions/{job_id}`

Acceptance:
- Status and errors are visible.

Dependencies:
- P2-02.

## P2-06: Tests and Docs

Summary:
- Verify pipeline correctness and document stages.

Scope:
- Add unit/integration tests for each stage.
- Update roadmap docs.

Acceptance:
- Tests pass; docs updated.

Dependencies:
- P2-03, P2-05.
