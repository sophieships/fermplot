# Ambitious Multi-Phase Architecture Plan

Purpose: provide a detailed, phase-by-phase structure to move from the current
application to the desired target state. This plan expands the high-level
roadmap with explicit capabilities, components, and exit criteria for each phase.

## Phase 1: Domain Model Expansion

Capabilities:
- Run/Experiment-centric data model.
- RunEvents and DataSource provenance.
- Absolute timestamps stored in curated measurements.

Core components:
- Experiment, Run, RunEvent, DataSource tables.
- Measurement time fields (ts_utc, time_source, timezone, ts_raw).
- Run-centric APIs with backward compatibility.

Exit criteria:
- All new data linked to Run.
- Run-based APIs available.
- Legacy data migrated or mapped to Runs.

## Phase 2: Staged Ingestion Pipeline

Capabilities:
- Raw -> Normalized -> Curated pipeline with provenance.
- Idempotent processing and replay support.

Core components:
- MeasurementRaw and MeasurementNormalized tables.
- IngestionJob table with status and step tracking.
- Pipeline runner with step-specific error reporting.
- Checksum and file retention for raw sources.

Critical changes:
- CSV processor writes raw and normalized stages.
- Curated data is derived from normalized stage.

Exit criteria:
- Ingestion is replayable.
- Data lineage is visible from raw to curated.

## Phase 3: Metric Governance and Unit Normalization

Capabilities:
- Metric identity includes method qualifiers.
- Unit conversion enforced during normalization.
- Approval workflow for new metrics.

Core components:
- Metric qualifiers (method, basis, wavelength, assay type).
- Metric versioning or revision history.
- Unit conversion tables or rules engine.
- Mapping persistence per DataSource.

Critical changes:
- Auto-created metrics are flagged and require approval.
- Unit normalization applied before curation.

Exit criteria:
- Metrics are unambiguous and reviewable.
- Unit conversions are consistent across data sources.

## Phase 4: Data Quality and Curation Actions

Capabilities:
- Quality rules beyond min/max ranges.
- Manual curation with audit trails.

Core components:
- Validation rules engine (rate-of-change, sensor freeze, warm-up artifacts).
- Segment-level flags for invalid/questionable data.
- Curation actions table (mark invalid, remap metric, add deviation notes).
- Audit log table (append-only).

Critical changes:
- Do not overwrite values; record corrections and flags.

Exit criteria:
- Validation rules are applied and visible in data outputs.
- Curation actions are recorded and reversible.

## Phase 5: Multi-Run Analytics and Alignment

Capabilities:
- 20+ run comparisons with alignment anchors.
- Derived metrics stored and reusable.

Core components:
- Bulk data endpoints with alignment modes (absolute, run start, event anchor).
- Optional cached/interpolated series storage.
- Derived metrics table with versioned parameters.
- Comparison UI: grid + overlay with synchronized interactions.

Critical changes:
- Add event-anchor alignment to analytics APIs.

Exit criteria:
- Multi-run comparison works across large run sets.
- Derived metrics can be reused without recomputation.

## Phase 6: Operational Context and Offline Assays

Capabilities:
- Offline assay integration and instrument context.
- Run exports and reproducibility packages.

Core components:
- Assay ingestion (CSV/manual, optional LIMS integration).
- Instrument calibration metadata storage.
- Equipment usage linked to Runs.
- "Everything for run X" export bundle.

Critical changes:
- Capture assay methods to prevent semantic mismatch.

Exit criteria:
- Offline assay data is usable in comparisons.
- Instrument context is available for audit and interpretation.

## Phase 7: Compliance-Ready Foundations

Capabilities:
- Governance and traceability aligned with Part 11 expectations.

Core components:
- RBAC with fine-grained permissions.
- E-signatures and approval workflows.
- Immutable audit log storage and access trails.
- Formal change control for metric and data edits.

Critical changes:
- Strengthen immutability and approval policies.

Exit criteria:
- Audit trail meets compliance readiness.
- Roles and approvals are enforceable.

## Cross-Cutting Engineering Practices

Data model:
- Indexing and partitioning for time-series performance.
- Consistent naming and schema documentation.

API:
- Single source of truth for endpoints.
- Versioning strategy for breaking changes.

Testing:
- Unit tests for metrics, ingestion, and validation.
- Integration tests for pipeline stages and run-centric APIs.

Documentation:
- Keep Phase docs updated as deliverables ship.
- Maintain API inventory and data model references.

Observability and Ops:
- Structured logging across ingestion stages and analytics.
- Job metrics (latency, failure rate, retry counts).
- Error reporting for ingestion and analysis failures.

Infrastructure considerations:
- Optional background job queue for ingestion (sync first, async later).
- Storage strategy for raw files and export bundles.
- Performance budgets for multi-run comparisons (max payload size, sampling).

---
This plan is intended to guide a multi-team effort with clear phase outcomes
while preserving flexibility for SME feedback.
