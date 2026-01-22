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

### Security Prerequisites (from SECURITY_BASELINE.md)

- [x] **CRIT-02**: Remove hardcoded credentials from `docker-compose.prod.yml`.
  - Replace with Docker secrets or `.env.prod` (gitignored).
  - Document credential rotation process.
- [ ] **CRIT-01**: Define authentication strategy document.
  - Choose between API key (Phase 1) vs JWT (later).
  - Document `AUTH_MODE` environment variable behavior.
- [ ] **HIGH-03**: Align API paths between frontend and backend.
  - Audit `frontend/src/lib/api/endpoints/*.ts` against backend routes.
  - Remove `/files/*` placeholders and align upload to `/api/upload`.
- [ ] **HIGH-02**: Migrate direct `fetch()` calls to `apiClient`.
  - `file-upload.tsx:41,93-96`
  - `use-bioprocess-data.ts:46,58`
  - `use-analysis.ts:56`

- [ ] Note tenant model decision (explicitly single-tenant or plan for multi-tenant).

## Phase 1 - Domain Model Expansion

- [x] Add Experiment and Run models; `experiment_id` nullable for MVP.
- [x] Add RunEvent and DataSource models and migrations.
- [x] Extend Measurement with `ts_utc`, `timezone`, `time_source`, `ts_raw`.
- [x] Add run-centric endpoints (`/runs/{run_id}`, `/runs/{run_id}/data`,
  `/runs/{run_id}/events`) while keeping file endpoints for compatibility.
- [x] Backfill script:
  - [x] Create Run per UploadedFile.
  - [x] Link UploadedFile as DataSource.
  - [x] Set `ts_utc` NULL for legacy relative-only data.
- [x] Migration runbook:
  - [x] Backup/restore steps.
  - [x] Downgrade testing or explicit rollback plan.
- [x] Update ingestion to create Run on upload and populate Run-related fields.
- [ ] Add model and endpoint tests (run-centric + legacy endpoints).

### Security Implementation (SECURITY_BASELINE.md)

- [x] **CRIT-01**: Implement authentication middleware.
  - Add `slowapi` and `python-jose` (or `pyjwt`) to requirements.
  - Create `backend/app/core/auth.py` with `AUTH_MODE` support.
  - Require auth for `POST`, `PUT`, `PATCH`, `DELETE` endpoints.
  - Allow `AUTH_MODE=disabled` only when `ENV=development`.
- [x] **HIGH-05**: Add rate limiting middleware.
  - Add `slowapi` to requirements.
  - Configure limits: upload (5/min), data endpoints (100/min).
- [x] **HIGH-01**: Restrict CORS in production.
  - Change `allow_methods=["GET", "POST", "PUT", "DELETE"]`.
  - Change `allow_headers=["Authorization", "Content-Type"]`.
  - Keep permissive settings only for `ENV=development`.
- [x] **HIGH-06**: Implement file content validation.
  - Add `python-magic` to requirements.
  - Validate MIME type matches `.csv` extension.
  - Add CSV formula injection mitigation for exports.
- [x] **MED-04**: Add query parameter bounds.
  - Add `max_points: int = Query(1000, ge=1, le=10000)` in `data.py`.
  - Audit all Query parameters for bounds.
- [x] **MED-02**: Document TLS termination strategy.
  - Add nginx HTTPS config template to `docker/nginx/`.
  - Document external load balancer option.
- [x] **Audit Logging**: Add append-only `audit_logs` table.
  - Capture: actor, action, target_type, target_id, timestamp, before/after.

## Phase 2 - Staged Ingestion Pipeline

- [ ] Add MeasurementRaw, MeasurementNormalized, IngestionJob tables.
- [ ] Implement pipeline steps (intake, parse, normalize, validate, curate).
- [ ] Add replayability with idempotent processing and job status tracking.
- [ ] Persist metric mapping decisions (MetricMapping table per DataSource).
- [ ] Define normalization scope: resolve metric + unit references in Phase 2, defer
  unit conversion to Phase 3.
- [ ] Document lineage links from raw -> normalized -> curated.
- [ ] Decide on async ingestion cutoff (file size/timeout) or implement queue.
- [ ] Add job status and ingestion history endpoints.

### Security Hardening

- [ ] **HIGH-07**: Implement encryption at rest for uploads (if required by compliance).
  - Document decision: encrypt vs rely on volume-level encryption.
- [ ] Add request logging middleware for audit trail foundation.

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
