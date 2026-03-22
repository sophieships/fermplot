# FermPlot Architecture Review (Principal Engineer Perspective)

Date: 2026-01-15
Reviewer context: software architecture + bioprocess engineering + lab operations.

## Executive Summary

FermPlot already has strong foundations: a clean Next.js frontend, a FastAPI backend
with multi-frequency CSV parsing, a metric library, and bioprocess calculations.
To evolve into a production-grade bioprocess analytics platform, the architecture
should explicitly model runs/experiments, preserve absolute timestamps, and formalize
a staged ingestion pipeline with provenance. The current codebase partially aligns
with these patterns but lacks core domain entities, a staging layer, and systematic
unit/metric normalization.

Key decisions confirmed:
- Add a Run/Experiment model.
- Store absolute timestamps for traceability and multi-run alignment.
- Support relative time views for comparison.
- Treat many frontend endpoints as placeholders; revise as needed.
- Formalize a staging/processing pipeline.

## Current High-Level Structure (Observed)

Backend:
- FastAPI app with routers in `backend/app/api/endpoints`.
- CSV ingestion + parsing in `backend/app/core/csv_processor.py`.
- Metric resolution in `backend/app/services/metric_resolver.py`.
- Bioprocess calculations in `backend/app/core/calculations.py`.
- Core data models in `backend/app/models/domain.py` and `backend/app/models/settings.py`.
- PostgreSQL with JSONB metadata and UUIDs.

Frontend:
- Next.js 15 App Router, feature-based organization under `frontend/src/features`.
- Typed API client in `frontend/src/lib/api`.
- Error boundaries, theme provider, and data visualization via ECharts.

Docs/Planning:
- Roadmap in `docs/FEATURE_ROADMAP.md`.
- Sphinx-based DB documentation in `backend/docs`.

## Target Patterns for Bioprocess Analytics Platforms

### 1) Explicit Domain Model for Runs and Lab Operations

Core entities that match lab reality and scale with complexity:
- Organization, Site, Facility (future).
- Equipment (bioreactor, sensor, instrument).
- Run/Experiment (the canonical unit of analysis).
- Batch (manufacturing) or Campaign (multi-batch).
- Sample (offline assays, lab measurements).
- Measurement (time-series data points).
- Metric Library (canonical metrics, aliases, validation ranges).
- Unit (unit conversion and standardization).
- Event/Annotation (phase changes, feed start, induction, alarms).
- Material/Media/Feed (optional, operations traceability).

Pattern: all time-series data must link to a Run and be traceable to its source
file, instrument, or assay.

### 2) Absolute Time with Relative Views

Store:
- Absolute timestamps in UTC for traceability.
- Original timezone for provenance.
- A run start timestamp for computed relative time.

Expose:
- Absolute timestamps for audit, lineage, and cross-run alignment.
- Relative time for comparison and modeling (t=0 = run start or event anchor).

### 3) Staged Ingestion Pipeline with Provenance

Preferred pipeline:
1. Intake: store raw files and checksum metadata.
2. Parse: extract raw rows and column mappings.
3. Normalize: resolve metric, unit, and time semantics.
4. Validate: enforce ranges, quality flags, and missing-value rules.
5. Curate: write canonical measurement records.
6. Analyze: compute derived metrics and summary statistics.
7. Publish: serve via API and analytics layers.

Key properties:
- Idempotent processing (rerun safely).
- Traceable lineage (raw -> normalized -> curated -> derived).
- Status tracking and auditability.

### 4) Metric Library + Unit Normalization

Canonical metrics with:
- Aliases and fuzzy match support.
- Unit standardization and conversions.
- Validation ranges per metric.
- Review workflow for auto-created metrics.

### 5) Analytics Layer with Reproducibility

Analyses should:
- Be deterministic and versioned.
- Record the parameters and data set version used.
- Store results for reuse and comparison.

## Alignment Assessment (Current vs Target)

Aligned:
- Metric library exists and is exposed via API.
- Parsing supports multi-frequency time columns.
- Modular FastAPI and Next.js layouts with feature boundaries.
- Error boundaries and typed API patterns.

Partially Aligned:
- Run/Experiment model is missing; `UploadedFile` is the only anchor.
- Absolute timestamps are parsed but normalized to hours; original time context is lost.
- Unit conversion is defined by models but not enforced in ingestion.
- Analysis is computed but not persisted or versioned.
- Metric resolution auto-creates metrics without a formal review workflow or mapping persistence.

Not Aligned:
- Staging/processing pipeline is not formalized.
- Multi-run comparison lacks APIs and data structures for alignment anchors.
- Governance (auth, audit, permissions) is not yet modeled.

## Recommended Target Architecture

### Domain Model (Minimum Viable Set)

Entities to add or formalize:
- Run: id, name, description, run_start_ts, timezone, status, metadata.
- RunPhase (optional MVP): run_id, phase_name, start_ts, end_ts.
- RunEvent/Annotation: run_id, ts, event_type, notes, attachments.
- DataSource: file_id, instrument_id, assay_id, import_method, checksum.
- Measurement (curated): run_id, metric_id, ts_utc, time_hours, value, unit_id, quality.
- MeasurementRaw (staged): run_id, file_id, column_name, ts_raw, value_raw, unit_raw.
- MeasurementDerived: run_id, metric_id, method, parameters, result, computed_at.

### Time Model

Store:
- `ts_utc` as a required field in curated measurements.
- `run_start_ts_utc` on Run.
- `timezone` (IANA) on Run and/or file.

Compute:
- `time_hours = (ts_utc - run_start_ts_utc)` for comparisons.
- Alternative alignment anchors (phase change, feed start) as optional offsets.

### Processing Pipeline

Introduce a processing job model:
- file_id, status, steps, started_at, finished_at, error, retries.

Pipeline stages:
- Parse -> Map -> Normalize -> Validate -> Curate -> Analyze.

### API Layer

Split responsibilities:
- Ingestion API: upload, job status, raw preview, mapping overrides.
- Data API: run-level data retrieval, multi-run alignment, filtered metrics.
- Metrics API: metric library management, approvals, unit rules.
- Analytics API: derived metrics, comparisons, and reports.

### Frontend Layer

Use the typed API client consistently:
- Replace direct fetches with `apiClient` in feature hooks.
- Keep placeholder endpoints but mark them as planned or remove to avoid drift.

## Observations on Current Codebase (Facts)

Backend strengths:
- CSV parsing handles repeated time columns and mixed sampling rates.
- Metric resolution supports exact and fuzzy matching with a seed library.
- Bioprocess calculations (growth rate, yield, peaks) exist.

Backend gaps:
- Only `UploadedFile` exists; no Run/Experiment.
- Absolute timestamps are converted to relative hours, losing traceability.
- Metric auto-creation can occur without review or mapping persistence.
- Unit conversion is not applied during ingestion.

Frontend strengths:
- Feature-based structure with error boundaries.
- Mature visualization and UI infrastructure.

Frontend gaps:
- Several API endpoints are defined but do not exist on the backend.
- Some features bypass the API client pattern.

## Suggested Next Steps (Phase Plan)

Phase 1 (Model + Pipeline Foundations)
- Introduce Run/Experiment model and RunEvent.
- Add raw/staged measurement tables for provenance.
- Store absolute timestamps and compute relative time at query time.
- Implement ingestion jobs with status tracking.

Phase 2 (Normalization + Governance)
- Unit normalization and conversion.
- Persist metric resolution decisions per data source.
- Add data quality flags and validation reporting.

Phase 3 (Multi-Run Analytics)
- Bulk data endpoints for multi-run alignment.
- Support alignment anchors (run start, phase change).
- Store and version derived analyses.

## Risks and Mitigations

- Risk: Metric misclassification in ingestion.
  Mitigation: persist mappings and require review for ambiguous cases.

- Risk: Pipeline scalability with synchronous ingestion.
  Mitigation: async job queue with idempotent stages and retry.

- Risk: Data model drift between frontend and backend.
  Mitigation: align API definitions or clearly mark placeholders.

## Open Design Questions for Review

1) Do we need separate Experiment and Run models, or can Run carry experiment metadata?
2) Which event anchors are required for alignment (e.g., inoculation, feed start)?
3) Do we need a dedicated raw data storage for regulatory audit, or is file storage enough?

---
End of review. This is a draft intended for refinement based on team feedback.
