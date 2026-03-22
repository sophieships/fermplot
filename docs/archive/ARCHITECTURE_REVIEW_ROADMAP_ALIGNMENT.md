# Architecture Review vs Feature Roadmap Alignment

Date: 2026-01-15
Scope: Compare `docs/ARCHITECTURE_REVIEW.md` with `docs/FEATURE_ROADMAP.md`,
identify major differences, and propose a unified, detailed plan.

## Source Documents

- Architecture review: `docs/ARCHITECTURE_REVIEW.md`
- Feature roadmap: `docs/FEATURE_ROADMAP.md`

## Major Differences (Review vs Roadmap)

### 1) Domain Foundations

Roadmap emphasis:
- Immediate feature delivery for Multi-Run Comparison and Rich Metric Library.
- Assumes current schema is sufficient for feature growth.

Review emphasis:
- Missing Run/Experiment entity is a structural blocker for traceability,
  alignment, and lab operations integration.
- UploadedFile alone is not a durable domain anchor.

Difference:
- Roadmap is feature-first; review is model-first. The review argues a
  Run/Experiment model should be the base layer for all future features.

### 2) Time Semantics

Roadmap emphasis:
- Time-series alignment for comparison is implied, but not explicit about
  absolute timestamps and provenance.

Review emphasis:
- Absolute timestamps in UTC are required for traceability and cross-run alignment.
- Relative time views (t=0) should be derived for comparisons.

Difference:
- Roadmap focuses on comparison mechanics; review makes time provenance a
  first-class requirement.

### 3) Pipeline and Provenance

Roadmap emphasis:
- CSV parsing and storage are operational and "done."
- Focus on adding APIs and UI for comparisons and metrics.

Review emphasis:
- Parsing is only one step; a staged pipeline (raw -> normalized -> curated)
  is needed for reproducibility and auditability.

Difference:
- Roadmap assumes ingestion is complete; review sees ingestion as incomplete
  without staging and job tracking.

### 4) Unit Normalization and Data Quality

Roadmap emphasis:
- Metric library enrichment (aliases, sub-metrics).

Review emphasis:
- Unit normalization and validation rules must be enforced during ingestion.
- Quality flags and data validation belong in the core pipeline.

Difference:
- Roadmap is metadata-focused; review is measurement integrity-focused.

### 5) Analytics Persistence

Roadmap emphasis:
- Comparison UI and API endpoints for analysis results.

Review emphasis:
- Derived metrics should be stored, versioned, and reproducible.

Difference:
- Roadmap leans on live calculations; review expects persisted analytics.

### 6) API Surface Discipline

Roadmap emphasis:
- Add new APIs for comparisons.

Review emphasis:
- Current frontend exposes endpoints not implemented in backend.
- API surface should align with backend to avoid drift.

Difference:
- Roadmap adds APIs; review prioritizes removing or marking placeholders.

## Unified Architecture Plan (Detailed)

This plan preserves the roadmap priorities, but explicitly stages the
foundational work required for correctness, traceability, and scale.

### Phase 0: Contract and Alignment Baseline

Goals:
- Establish stable domain contracts and remove API drift.

Work:
- Decide on Run vs Experiment split:
  - Option A: Run as primary entity with experiment metadata embedded.
  - Option B: Experiment as parent, Run as child (recommended for scale).
- Confirm time semantics:
  - Store `ts_utc` for all measurements.
  - Compute `time_hours` from `run_start_ts_utc` for comparisons.
- Audit frontend API endpoints:
  - Mark placeholders or remove endpoints that are not planned.
  - Update frontend hooks to use the shared API client consistently.

Deliverables:
- Written domain contract (Run, Experiment, Measurement, Event).
- Updated API inventory list with status (implemented / planned / deprecated).

### Phase 1: Domain and Data Model Foundations

Goals:
- Introduce a durable domain model aligned with lab operations.

Schema additions (minimum viable):
- Experiment (optional): id, name, objective, owner, metadata.
- Run: id, experiment_id, name, run_start_ts_utc, timezone, status, metadata.
- RunEvent: run_id, ts_utc, event_type, notes, attachments.
- DataSource: run_id, file_id, instrument_id, checksum, import_method.

Measurement model changes:
- Curated Measurement must include:
  - run_id, measurement_type_id, ts_utc, time_hours, unit_id, quality.
- Preserve existing metadata fields for traceability.

Deliverables:
- Migration scripts and updated ORM models.
- Backfill strategy for existing UploadedFile data.

### Phase 2: Staged Ingestion Pipeline

Goals:
- Formalize raw-to-curated data flow with provenance and validation.

Pipeline stages:
1) Intake: store raw file + checksum + file metadata.
2) Parse: extract raw rows with column and unit context.
3) Normalize: resolve metric code + unit mappings.
4) Validate: apply rules and produce quality flags.
5) Curate: write canonical measurements with ts_utc + time_hours.
6) Analyze: compute derived metrics (optional in this phase).

Required tables:
- MeasurementRaw: run_id, file_id, column_name, ts_raw, value_raw, unit_raw.
- MeasurementNormalized: resolved metric code, normalized unit, parse status.
- Measurement (curated): canonical data.

Job tracking:
- IngestionJob: file_id, status, step, started_at, finished_at, error.

Deliverables:
- Job status API endpoints.
- Idempotent ingestion logic.

### Phase 3: Rich Metric Library (Roadmap Priority #1)

Goals:
- Make metrics reliable and auditable.

Work:
- Persist metric resolution decisions per data source.
- Introduce explicit review workflow for auto-created metrics.
- Add sub-metric hierarchies (if not already complete).
- Enforce validation_min and validation_max during ingestion.
- Unit conversion rules and lookup for common bioprocess units.

Deliverables:
- Metric review UI + endpoints.
- Unit conversion service or lookup table.
- Ingestion rejects or flags out-of-range values.

### Phase 4: Multi-Run Comparison (Roadmap Priority #2)

Goals:
- Enable aligned, scalable comparisons with correct time semantics.

Backend:
- Bulk data endpoint for multiple runs:
  - params: run_ids, metrics, interpolated, max_points_per_run.
  - alignment: absolute time, run start, or event anchor.
- Option to return either raw or interpolated grids.

Frontend:
- Comparison view modes:
  - Small multiples grid (virtualized).
  - Overlay chart with synchronized zoom/hover.
- UI controls for alignment anchor and metric selection.

Deliverables:
- `/analytics/compare` route and toolbar entry.
- Bulk API in backend with alignment strategy.

### Phase 5: Derived Metrics and Reproducibility

Goals:
- Persist analytic outputs for audit and performance.

Work:
- Add MeasurementDerived table:
  - run_id, metric_id, method, params, results, computed_at, version.
- Store growth rate, yield, and peak detection results.
- Enable comparison queries to use derived outputs when available.

Deliverables:
- Derived metrics API.
- Caching and versioning strategy.

### Phase 6: Lab Operations Extensions

Goals:
- Expand into operational traceability and QA.

Work:
- Experiment grouping and campaign views.
- Event annotations with attachments.
- Equipment usage link to runs.
- Data lineage visualization.

Deliverables:
- Run timeline with events.
- Equipment usage integration (optional).

## Risks and Mitigations

- Risk: Overbuilding before features.
  Mitigation: Phase the domain and pipeline work just enough to support
  the two immediate roadmap priorities.

- Risk: Data model drift between frontend and backend.
  Mitigation: API contract checklist in Phase 0, remove placeholders.

- Risk: Unit mismatch and metric misclassification.
  Mitigation: Persisted mappings, review workflows, conversion rules.

## Immediate Decisions Needed

1) Run vs Experiment structure (single entity vs parent-child).
2) Minimum required alignment anchors (run start, phase change, event).
3) How much raw data to store for compliance vs storage cost.

---
End of alignment report. Intended as a working document to refine with the team.
