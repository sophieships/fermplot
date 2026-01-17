# Phase 6 Plan: Operational Context and Offline Assays

Purpose: integrate offline assays, instrument context, and exports that reflect
real lab workflows.

## Objectives

1) Support offline assay ingestion (CSV/manual; optional LIMS later).
2) Capture instrument calibration context and probe metadata.
3) Link equipment usage to runs.
4) Provide full run export packages.

## Inputs (Current State)

- Ingestion assumes time-series CSVs only.
- No assay method or instrument calibration storage.

## Deliverables

1) Assay ingestion:
   - Offline assay schema and endpoints.
   - Assay method metadata captured with measurements.

2) Instrument context:
   - Probe ID, calibration timestamp, coefficients.
   - Sensor swaps or changes recorded as events.

3) Equipment linkage:
   - Link equipment usage records to Run.

4) Exports:
   - "Everything for run X" export bundle (raw + normalized + curated + events).

## Critical Changes

- Offline assays must be tagged with assay method to avoid semantic drift.
- Instrument context should be queryable for comparisons.

## Checks and Exit Criteria

- Offline assay data is visible in run analytics.
- Calibration metadata is stored and referenced.
- Run export includes all required artifacts.

## Outputs and Locations

- Models: `backend/app/models`
- APIs: `backend/app/api/endpoints`
- Docs: `docs/roadmap/phase_6`
