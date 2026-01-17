# Phase Task Checklist

Purpose: actionable checklist by phase, derived from roadmap plans and the
verified findings in `docs/roadmap/unified_review.md`.

## Phase 0 - Contracts and Alignment

- [ ] Confirm Run/Experiment decision (Option B with nullable `experiment_id`) and
  update any dependent docs if needed.
- [ ] Confirm legacy `ts_utc` policy (NULL when only `time_hours` exists).
- [ ] Confirm unreviewed metric visibility policy (visible but flagged).
- [ ] Confirm Phase 5 performance targets (limits and latency budgets).
- [ ] Publish `docs/roadmap/SECURITY_BASELINE.md` and align Phase 0/1 plans to it.
- [ ] Update API inventory and mark placeholders as planned or deprecated.
- [ ] List "minor refactors" explicitly (API path alignment, move direct fetches
  to `apiClient`) and decide which happen in Phase 0.
- [ ] Note tenant model decision (explicitly single-tenant or plan for multi-tenant).

## Phase 1 - Domain Model Expansion

- [ ] Add Experiment and Run models; `experiment_id` nullable for MVP.
- [ ] Add RunEvent and DataSource models and migrations.
- [ ] Extend Measurement with `ts_utc`, `timezone`, `time_source`, `ts_raw`.
- [ ] Add run-centric endpoints (`/runs/{run_id}`, `/runs/{run_id}/data`,
  `/runs/{run_id}/events`) while keeping file endpoints for compatibility.
- [ ] Backfill script:
  - [ ] Create Run per UploadedFile.
  - [ ] Link UploadedFile as DataSource.
  - [ ] Set `ts_utc` NULL for legacy relative-only data.
- [ ] Migration runbook:
  - [ ] Backup/restore steps.
  - [ ] Downgrade testing or explicit rollback plan.
- [ ] Update ingestion to create Run on upload and populate Run-related fields.
- [ ] Add model and endpoint tests (run-centric + legacy endpoints).
- [ ] Implement baseline security controls (auth, audit log, upload hardening).

## Phase 2 - Staged Ingestion Pipeline

- [ ] Add MeasurementRaw, MeasurementNormalized, IngestionJob tables.
- [ ] Implement pipeline steps (intake, parse, normalize, validate, curate).
- [ ] Add replayability with idempotent processing and job status tracking.
- [ ] Persist metric mapping decisions (MetricMapping table per DataSource).
- [ ] Document lineage links from raw -> normalized -> curated.
- [ ] Decide on async ingestion cutoff (file size/timeout) or implement queue.
- [ ] Add job status and ingestion history endpoints.

## Phase 3 - Metric Governance and Unit Normalization

- [ ] Add metric qualifiers (method, basis, wavelength, assay_type).
- [ ] Add metric versioning/revision history.
- [ ] Implement unit conversion rules or conversion table.
- [ ] Enforce unit normalization during normalization stage.
- [ ] Add metric review workflow with `is_reviewed` surfaced in API/UI.
- [ ] Ensure unreviewed metrics remain visible but flagged.

## Phase 4 - Data Quality and Curation Actions

- [ ] Implement validation rules (rate-of-change, sensor freeze, warm-up artifacts).
- [ ] Add segment-level quality flags on normalized measurements.
- [ ] Add CurationAction and AuditLog tables (append-only).
- [ ] Expose APIs to apply curation actions and query audit logs.
- [ ] Ensure corrections are reversible and raw data remains immutable.

## Phase 5 - Multi-Run Analytics and Alignment

- [ ] Implement bulk data endpoint (use Phase 5 alignment modes).
- [ ] Support alignment modes: absolute, run_start, event_anchor.
- [ ] Add performance limits and truncation behavior:
  - [ ] Max runs per request: 25 soft / 50 hard.
  - [ ] Max points per run: 5,000.
  - [ ] Response size cap: 50 MB with `truncated=true`.
  - [ ] Latency targets: <=2s (dev), <=5s worst-case.
- [ ] Add DerivedMetrics storage and (optional) cached/interpolated series.
- [ ] Implement comparison UI (grid + overlay) with synced interactions.

## Phase 6 - Operational Context and Offline Assays

- [ ] Implement offline assay ingestion (CSV/manual).
- [ ] Capture assay method metadata for interpretability.
- [ ] Add instrument calibration metadata (probe ID, calibration time, coeffs).
- [ ] Link equipment usage to Runs.
- [ ] Provide "everything for run X" export bundle.

## Phase 7 - Compliance-Ready Foundations

- [ ] Implement RBAC roles and permission checks.
- [ ] Add approval workflows and e-signature hooks (future-ready).
- [ ] Enforce immutable audit logs and access trails.
- [ ] Formalize change control for metric and data edits.
