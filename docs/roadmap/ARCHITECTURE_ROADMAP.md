# FermPlot Architecture Roadmap

I agree with the admin-first approach to accelerate MVP delivery. As long as we
build auditability and provenance from day one, we can layer role-based access,
signatures, and stricter compliance later without re-architecting the core.

Date: 2026-01-15
Purpose: Consolidate architectural decisions and the steps required to move from
the current application to the desired target state. No time estimates.

## Key Design Decisions (High-Level)

1) Run/Experiment-centric domain model.
   - The primary unit is a Run (per vessel execution), optionally grouped under
     an Experiment (DOE or campaign umbrella).

2) Absolute time as primary, relative time as derived.
- Store measurements with `ts_utc` when available, plus source timezone and time source.
- Compute relative time (t=0) from run start or an event anchor.

3) Staged ingestion pipeline with provenance.
   - Raw -> Normalized -> Curated -> Analyzed, with job tracking and replay.

4) Metric identity includes method/provenance qualifiers.
   - Metrics are not just names; definitions can include method, basis, or
     wavelength to avoid silent semantic drift.

5) Validation is "quality + plausibility."
   - Beyond ranges, include rate-of-change, sensor freeze, and artifact rules.

6) Event annotations are first-class for alignment.
   - Support phase changes, feed start, inoculation, induction, etc.

7) Admin-first development with audit-ready foundations.
   - Build a complete feature set for admins first; add roles later.

## Current System Baseline (Observed)

Backend:
- FastAPI application with CSV upload, parsing, metric resolution, and analysis.
- PostgreSQL with models: Unit, MeasurementType, Measurement, UploadedFile.
- Multi-frequency time parsing and unit extraction.
- Metric resolver with alias/fuzzy matching and auto-create behavior.

Frontend:
- Next.js App Router with feature-driven UI.
- Upload UI, analytics view (ECharts), runs table (AG-Grid).
- Typed API client with Zod validation.

## Target Functional Requirements (Summary)

- Run/Experiment-aware data model for lab reality and traceability.
- Absolute timestamps with preserved timezone and time source.
- Staged ingestion pipeline with provenance and reprocessing.
- Metric governance with method qualifiers and review workflows.
- Data-quality validation and curation actions.
- Multi-run analytics (20+ runs) with alignment anchors and caching.
- Auditability foundation (logs, lineage, immutable raw retention).
- Offline assay integration and instrument context.

## Architecture Roadmap

### Phase 0: Domain Contracts and API Alignment

Goal:
- Establish stable semantics and reduce API drift.

Already implemented:
- CSV ingestion + metric resolution.
- Metric library with aliases and admin endpoints.

Add / Change:
- Define Run vs Experiment semantics and metadata schema.
- Define time authority order (controller/historian/export).
- Define t=0 anchors and event taxonomy.
- Document API inventory (implemented vs planned), remove or mark placeholders.

Critical changes:
- Establish a single, shared API contract to prevent frontend/backend divergence.

### Phase 1: Domain Model Expansion

Goal:
- Move from file-centric to Run/Experiment-centric architecture.

Already implemented:
- Measurement and MeasurementType models.
- UploadedFile metadata.

Add / Change:
- Add Experiment (optional) and Run entities.
- Add RunEvent (phase, feed, induction, alarms).
- Add DataSource: link run to file/instrument/assay provenance.
- Extend Measurement to include `ts_utc`, `time_source`, `time_hours`.

Critical changes:
- UploadedFile becomes a data source, not the primary anchor.
- Migrate existing data to associate measurements with Run.

### Phase 2: Staged Ingestion Pipeline

Goal:
- Ensure reproducibility and auditability of ingestion.

Already implemented:
- CSV parsing and metric resolution logic.

Add / Change:
- MeasurementRaw: raw values + raw timestamp + column context.
- MeasurementNormalized: resolved metric, normalized unit, parse status.
- IngestionJob: status, step, errors, retry counts.
- Idempotent pipeline runner (sync now, async later).

Critical changes:
- Update CSV processor to write raw/normalized stages.
- Track provenance and checksum at intake.

### Phase 3: Metric Governance and Unit Normalization

Goal:
- Prevent semantic drift and enforce consistent units.

Already implemented:
- Metric library with aliases and fuzzy matching.

Add / Change:
- Metric qualifiers: method, basis, wavelength, assay type.
- Metric versioning (allow definitions to evolve without altering history).
- Unit conversion rules (per metric or unit type).
- Approval workflow for auto-created metrics.

Critical changes:
- Auto-created metrics must be reviewed or flagged before "production" use.
- Unit conversion applied during normalization.

### Phase 4: Data Quality + Curation Actions

Goal:
- Encode lab realities and allow reversible corrections.

Already implemented:
- Range metadata exists on metrics.

Add / Change:
- Validation rules: rate-of-change, sensor freeze, negative physics, warm-up artifacts.
- Segment-level flags for invalid or questionable intervals.
- Curation actions: mark invalid, correct mapping, attach deviation notes.
- Audit log of all curation actions and mapping changes.

Critical changes:
- Store both original and corrected values with lineage.

### Phase 5: Multi-Run Analytics and Alignment

Goal:
- Enable 20+ run comparisons with event-aware alignment.

Already implemented:
- Single-run analytics and visualization.

Add / Change:
- Bulk data API for multiple runs with alignment anchors.
- Optional cached/interpolated series for performance.
- Derived metrics storage with versioned parameters.
- Comparison UI: grid + overlay, synced zoom/hover.

Critical changes:
- Use event anchors for alignment, not just run start.

### Phase 6: Operational Context and Offline Assays

Goal:
- Integrate real lab workflows and sparse assay data.

Already implemented:
- CSV ingestion for time-series.

Add / Change:
- Offline assay ingestion (CSV, manual entry, optional LIMS integration).
- Instrument calibration metadata (probe ID, calibration time, coefficients).
- Equipment usage linking to Runs.
- Export packages ("everything for run X").

Critical changes:
- Ensure assay method metadata is captured for interpretability.

### Phase 7: Compliance-Ready Foundations (Later)

Goal:
- Prepare for Part 11 without blocking MVP.

Already implemented:
- Basic auditability through metadata and logs (partial).

Add / Change:
- Immutable audit log storage and access trails.
- Role-based access control and approvals.
- E-signature workflow for critical changes (future).

Critical changes:
- Keep raw data immutable and maintain mapping history.

## Admin-First Development Strategy

Principle:
- Build full capability with a single admin role to move quickly.

What this means:
- All admin-only operations (metric approval, corrections, mapping changes)
  are enabled from the start.
- Audit logs and provenance are still required for future compliance.
- Role-based access, approval workflows, and e-signatures are deferred.

## Critical Changes to Existing Components

- CSV processing must preserve absolute timestamps and raw values.
- Metric resolution must persist decisions and handle versioned definitions.
- Measurements must reference Runs (not just files).
- APIs must expose alignment anchors and multi-run bulk queries.
- Frontend must use unified API contracts (avoid placeholder drift).

## Deliverables Checklist (Cross-Cutting)

Data model:
- Run/Experiment, RunEvent, DataSource, MeasurementRaw, MeasurementNormalized.

Pipeline:
- IngestionJob tracking and idempotent processing steps.

Metrics:
- Qualifiers, unit normalization, approval workflow.

Validation:
- Range + quality rules, segment-level flags, curation actions.

Analytics:
- Stored derived metrics, multi-run comparison endpoints.

Auditability:
- Provenance, immutable raw retention, action logs.

---
This roadmap consolidates the architectural direction and key steps to evolve
the current platform into a run-centric, audit-ready bioprocess analytics system.
