# Phase 2 Plan: Staged Ingestion Pipeline

Purpose: move ingestion to a raw -> normalized -> curated pipeline with
provenance, job tracking, and replay support. This is the foundation for audit
and reprocessing when mappings or rules evolve.

## Objectives

1) Add raw and normalized measurement staging tables.
2) Add ingestion job tracking with step-level status.
3) Refactor CSV ingestion to write raw then normalized then curated.
4) Make ingestion idempotent and replayable.
5) Expose pipeline status via API.

## Inputs (Current State)

- CSV ingestion writes directly to curated measurements.
- Metric resolver runs inline without persisted mapping history.
- UploadedFile tracks some metadata, but not full provenance.

## Deliverables

1) Tables:
   - MeasurementRaw
   - MeasurementNormalized
   - IngestionJob
   - MetricMapping (per DataSource resolution history)

2) Pipeline runner:
   - Step orchestration (intake, parse, normalize, validate, curate)
   - Error handling and status transitions

3) APIs:
   - Job status endpoints
   - Run ingestion history endpoints

4) Documentation:
   - Ingestion sequence diagrams
   - Data lineage overview

## Pipeline Stages

1) Intake:
   - Store raw file checksum and metadata.
   - Create DataSource and IngestionJob.

2) Parse:
   - Extract raw rows and timestamps.
   - Populate MeasurementRaw.

3) Normalize:
   - Resolve metric codes and unit references.
   - Persist mapping decisions (MetricMapping) for replayability.
   - Populate MeasurementNormalized with normalized identifiers and raw values
     (unit conversion deferred to Phase 3).

4) Validate:
   - Apply basic structural checks (not full quality rules yet).
   - Record flags on MeasurementNormalized.

5) Curate:
   - Write canonical Measurement rows.

## Critical Changes

- CSV processor must write raw/normalized stages before curation.
- All curated measurements must carry lineage to raw/normalized records.

## Checks and Exit Criteria

- Ingestion can be replayed without duplication.
- Job status can be queried and errors inspected.
- Data lineage from raw to curated is traceable.

## Outputs and Locations

- Models: `backend/app/models`
- Pipeline services: `backend/app/services`
- APIs: `backend/app/api/endpoints`
- Docs: `docs/roadmap/phase_2`
