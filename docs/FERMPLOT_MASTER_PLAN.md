# fermPlot — Master Plan & Feature Inventory

**Generated**: 2026-03-20
**Purpose**: Single source of truth consolidating all 40 planning documents into one actionable reference. Designed to be reviewed by a coding agent for implementation status verification, then translated into project management issues.

---

## 1. Project Overview

**fermPlot** is a bioprocess analytics platform evolving from a single-run CSV visualization tool into a comprehensive system supporting R&D scientists (process development, clone selection) and Manufacturing/QA teams (process monitoring, batch release, compliance).

**Tech Stack**: Next.js 15 frontend + FastAPI backend + PostgreSQL + ECharts for visualization + AG-Grid for tables.

**Target Scale**: 20+ simultaneous run comparisons for campaign analysis.

---

## 2. Current State (What Exists Today)

### 2.1 Backend (FastAPI + PostgreSQL)

| Capability | Status | Key Files |
|---|---|---|
| CSV upload with validation | Built | `backend/app/api/endpoints/upload.py` |
| Multi-frequency time-series parsing | Built | `backend/app/core/csv_processor.py` |
| Unit extraction from CSV headers | Built | `backend/app/core/csv_processor.py` |
| Raw data retrieval (`GET /data/{file_id}`) | Built | `backend/app/api/endpoints/data.py` |
| Interpolated data endpoint | Built | `backend/app/api/endpoints/data.py` |
| Growth rate calculation | Built | `backend/app/core/calculations.py` |
| Yield analysis | Built | `backend/app/core/calculations.py` |
| Peak detection | Built | `backend/app/core/calculations.py` |
| Metric resolver (alias + fuzzy matching) | Built | `backend/app/services/metric_resolver.py` |
| Metrics CRUD API | Built | `backend/app/api/endpoints/metrics.py` |
| Settings API | Built | `backend/app/api/endpoints/settings.py` |
| Sphinx-based DB documentation | Built | `backend/docs` |

**Database Models (Original)**:
- `Unit` — measurement unit definitions
- `MeasurementType` — standardized measurement types (acts as metric library)
- `UploadedFile` — file upload tracking
- `Measurement` — time-series data storage

### 2.2 Frontend (Next.js 15)

| Capability | Status | Key Files |
|---|---|---|
| Single-run visualization (ECharts) | Built | `frontend/src/features/analytics/` |
| Runs table (AG-Grid) | Built | `frontend/src/features/runs/` |
| File upload interface | Built | `frontend/src/features/upload/` |
| Dashboard with widgets | Built | `frontend/src/components/dashboard/` |
| Dark/light theme | Built | `frontend/src/components/theme-provider.tsx` |
| Keyboard shortcuts | Built | `frontend/src/lib/keyboard-shortcuts/` |
| Typed API client (Zod validation) | Built | `frontend/src/lib/api/` |

### 2.3 Known Gaps in Existing Code (Pre-Roadmap)

- **No Run/Experiment entity** — `UploadedFile` is the only data anchor
- **Absolute timestamps discarded** — CSV timestamps converted to relative hours, originals deleted
- **Metric auto-creation without review** — fuzzy matching can create unreviewed metrics silently
- **Unit conversion not enforced** — values stored in source units without normalization
- **Frontend placeholder endpoints** — multiple API endpoints defined in frontend that don't exist on backend (analytics, bioprocess, files, equipment)
- **Direct fetch bypasses API client** — some frontend components use raw `fetch()` instead of typed `apiClient`
- **No authentication or authorization** — all endpoints publicly accessible
- **Hardcoded DB credentials** — in `docker-compose.prod.yml`
- **No audit logging** — requirements defined but not implemented
- **No rate limiting** on upload endpoint
- **CORS overly permissive** — `allow_methods=["*"]`, `allow_headers=["*"]`
- **No HTTPS configuration** in production Docker Compose

---

## 3. Phase-by-Phase Feature Inventory

### Phase 0: Domain Contracts and API Alignment

**Goal**: Establish stable semantics and eliminate API drift so all later phases build on a coherent foundation. Documentation and decisions phase — no new features.

#### P0-01: Define Run vs Experiment Semantics
- **Decision needed**: Option A (Run-only with experiment metadata) vs Option B (Experiment parent + Run child) — Option B recommended
- **Deliverable**: `domain-contract.md` with Run/Experiment definitions, lifecycle states (`draft → running → completed → archived`), and required metadata fields
- **Required Run metadata**: name, status, run_start_ts_utc, timezone
- **Recommended metadata**: strain/clone, media/feed lot IDs, working volume, bioreactor model, setpoint recipe, operator, objective/notes
- **Files to check**: `docs/roadmap/phase_0/domain-contract.md`

#### P0-02: Time Authority and Alignment Specification
- **Define**: time source precedence (controller > historian > export > manual), required fields (ts_utc, timezone, time_source, ts_raw), alignment anchors (run_start, inoculation, induction, feed_start), clock drift/DST handling
- **Files to check**: `docs/roadmap/phase_0/time-model.md`

#### P0-03: API Inventory and Gap Matrix
- **Catalog**: all backend endpoints vs frontend endpoint usage, identify placeholders
- **Files to check**: `docs/roadmap/phase_0/api-inventory.md`

#### P0-04: Frontend Alignment Notes
- **Document**: direct fetch usage, candidates for migration to `apiClient`, naming/path inconsistencies
- **Key issue**: frontend uses `/files/upload` but backend exposes `/api/upload`
- **Files to check**: `docs/roadmap/phase_0/alignment-notes.md`

#### P0-05: Admin-First Governance Definition
- **Define**: admin-only actions (metric approvals, mapping edits, data flags), minimal audit log schema, deferred compliance features
- **Files to check**: `docs/roadmap/phase_0/governance-notes.md`

#### P0-06: Security Baseline Publication
- **Publish**: `SECURITY_BASELINE.md` and align Phase 0/1 plans to it
- **Includes**: secrets management, auth modes, audit logging, time provenance, upload hardening, request bounds, CORS, TLS

#### P0-07: Phase 0 Review Pack
- **Bundle**: all Phase 0 docs into stakeholder-ready review with cross-references

---

### Phase 1: Domain Model Expansion + Security Baseline

**Goal**: Move from file-centric to Run/Experiment-centric architecture. Implement baseline security controls.

**Phase 1 was reported as completed (PR #61 merged, 2026-01-21)** — but needs verification by coding agent.

#### P1-01: Add Run and Experiment Models
- **Add**: `Experiment` model (optional parent, nullable `experiment_id`), `Run` model (primary data anchor with lifecycle status, start/end timestamps, required metadata)
- **Files to check**: `backend/app/models/` for Experiment and Run ORM models, `backend/alembic/versions/` for migrations

#### P1-02: Add RunEvent and DataSource Models
- **Add**: `RunEvent` (event_type taxonomy, ts_utc, notes), `DataSource` (links Run to UploadedFile with checksum metadata)
- **Files to check**: `backend/app/models/` for RunEvent and DataSource

#### P1-03: Extend Measurement Time Fields
- **Add to Measurement**: `ts_utc` (nullable for legacy), `timezone`, `time_source`, `ts_raw`
- **Files to check**: `backend/app/models/domain.py` Measurement model

#### P1-04: Backfill Existing Data to Runs
- **Script**: create Run per UploadedFile, link as DataSource, link Measurements to Run, leave ts_utc NULL for legacy relative-only data
- **Files to check**: backfill script or migration, `docs/migration/phase1_runbook.md`

#### P1-05: Run-Centric API Endpoints
- **Add**: `GET /runs/{run_id}`, `GET /runs/{run_id}/data`, `GET /runs/{run_id}/events`
- **Keep**: file-based endpoints for backward compatibility
- **Files to check**: `backend/app/api/endpoints/` for run endpoints

#### P1-06: Update Ingestion to Create Runs
- **Modify**: upload flow to create Run + DataSource, store ts_utc and time_source per spec
- **Files to check**: `backend/app/api/endpoints/upload.py`, `backend/app/core/csv_processor.py`

#### P1-07: Tests and Documentation
- **Add**: model tests, API tests for run-centric endpoints
- **Files to check**: `backend/tests/`

#### P1-SEC-01: Authentication Middleware (CRIT-01)
- **Implement**: `AUTH_MODE` support (`api_key` for prod, `disabled` only when `ENV=development`)
- **Require auth for**: all mutating endpoints (POST, PUT, PATCH, DELETE)
- **Files to check**: `backend/app/core/auth.py`

#### P1-SEC-02: Rate Limiting (HIGH-05)
- **Add**: `slowapi` middleware, upload (5/min), data endpoints (100/min)
- **Files to check**: `backend/app/main.py` or middleware config

#### P1-SEC-03: Restricted CORS (HIGH-01)
- **Change**: explicit methods/headers instead of `["*"]`, permissive only for `ENV=development`
- **Files to check**: `backend/app/main.py` CORS config

#### P1-SEC-04: File Content Validation (HIGH-06)
- **Add**: MIME type verification with `python-magic`, CSV formula injection mitigation
- **Files to check**: `backend/app/api/endpoints/upload.py`

#### P1-SEC-05: Query Parameter Bounds (MED-04)
- **Add**: `max_points` capped at 10,000, audit all Query parameters for bounds
- **Files to check**: `backend/app/api/endpoints/data.py`

#### P1-SEC-06: TLS Termination Documentation (MED-02)
- **Add**: nginx HTTPS config template, document external LB option
- **Files to check**: `docker/nginx/`

#### P1-SEC-07: Audit Logging Table (HIGH-08)
- **Add**: append-only `audit_logs` table (actor, action, target_type, target_id, timestamp, before/after)
- **Files to check**: `backend/app/models/` for AuditLog model, migration

#### P1-SEC-08: Remove Hardcoded Credentials (CRIT-02)
- **Remove**: plaintext creds from `docker-compose.prod.yml`, use Docker secrets or `.env.prod`
- **Marked as done in checklist** — verify
- **Files to check**: `docker-compose.prod.yml`, `.env.prod.example`

---

### Phase 2: Staged Ingestion Pipeline

**Goal**: Move ingestion to raw → normalized → curated pipeline with provenance, job tracking, and replay support.

#### P2-01: Add Staging Tables
- **Add**: `MeasurementRaw` (raw parsed values with raw timestamp and column context), `MeasurementNormalized` (resolved metric, normalized unit, parse status), `MetricMapping` (persisted resolution history per DataSource)
- **Files to check**: `backend/app/models/` for new staging models

#### P2-02: Add IngestionJob Tracking
- **Add**: `IngestionJob` table with status transitions, step tracking, error fields
- **Files to check**: `backend/app/models/`

#### P2-03: Refactor CSV Ingestion to Staged Pipeline
- **Implement 5 stages**: Intake (raw file checksum + DataSource) → Parse (populate MeasurementRaw) → Normalize (resolve metrics + units into MeasurementNormalized, defer unit conversion to Phase 3) → Validate (structural checks, record flags) → Curate (write canonical Measurement rows)
- **Critical**: CSV processor must write raw/normalized stages before curation; all curated measurements must carry lineage
- **Files to check**: `backend/app/services/` for pipeline runner, `backend/app/core/csv_processor.py`

#### P2-04: Idempotent Reprocessing
- **Add**: reprocess endpoint or CLI, prevent duplicates on reruns
- **Files to check**: `backend/app/api/endpoints/` for reprocess endpoint

#### P2-05: Pipeline Status APIs
- **Add**: `GET /runs/{run_id}/ingestions`, `GET /ingestions/{job_id}`
- **Files to check**: `backend/app/api/endpoints/`

#### P2-06: Tests and Documentation
- **Add**: pipeline sequence diagrams, tests for each stage
- **Security**: implement encryption at rest for uploads if required (HIGH-07), add request logging middleware

---

### Phase 3: Metric Governance and Unit Normalization

**Goal**: Make metrics unambiguous, versionable, and consistently normalized across data sources.

#### P3-01: Add Metric Qualifiers
- **Extend MeasurementType**: method, basis, wavelength, assay_type fields
- **Files to check**: `backend/app/models/domain.py` MeasurementType

#### P3-02: Add Metric Versioning
- **Add**: `MetricRevision` table or version fields, API returns current version + history
- **Files to check**: `backend/app/models/`

#### P3-03: Persist Mapping Decisions
- **Add**: mapping table (DataSource + column → Metric), use before fuzzy matching
- **Files to check**: `backend/app/models/`, `backend/app/services/metric_resolver.py`

#### P3-04: Unit Normalization Rules
- **Add**: unit conversion tables/rules, apply during normalization stage
- **Files to check**: `backend/app/services/` for conversion service

#### P3-05: Metric Approval Workflow
- **Implement**: auto-created metrics flagged as unreviewed, admin approve/reject flow, visible but flagged in outputs
- **Files to check**: `backend/app/api/endpoints/metrics.py` for review endpoints

#### P3-06: Tests and Documentation

---

### Phase 4: Data Quality and Curation Actions

**Goal**: Implement data quality rules and curation workflows with audit trails.

#### P4-01: Data Quality Rules Engine
- **Implement**: rate-of-change checks, sensor freeze detection, warm-up artifact detection, negative physics checks
- **Apply during**: validation stage of pipeline

#### P4-02: Quality Flags on Normalized Data
- **Add**: quality status and reason fields on `MeasurementNormalized`

#### P4-03: CurationAction Table
- **Add**: action types (mark invalid, remap metric, add deviation note), store before/after context, link to Run

#### P4-04: AuditLog Table (Append-Only)
- **Ensure**: all curation actions emit audit entries, log actor/action/target/timestamp/before/after
- **Note**: basic audit_logs table should already exist from Phase 1 security work

#### P4-05: Curation APIs
- **Add**: endpoints to apply curation actions, fetch action history, query audit logs

#### P4-06: Tests and Documentation

---

### Phase 5: Multi-Run Analytics and Alignment

**Goal**: Enable 20+ run comparisons with alignment anchors and reusable derived metrics.

#### P5-01: Bulk Data Endpoint
- **Implement**: `POST /runs/data/bulk` (or `POST /api/data/bulk`) with metrics filter, max_points
- **Performance limits**: max 25 runs soft / 50 hard, max 5,000 points per run, 50MB response cap with `truncated=true`, ≤2s latency for 20 runs × 1,000 points

#### P5-02: Alignment Anchor Support
- **Implement**: alignment modes — absolute (ts_utc), run_start (run_start_ts_utc), event_anchor (selected RunEvent type)
- **Return**: alignment metadata in response

#### P5-03: Derived Metrics Storage
- **Add**: `DerivedMetrics` table with versioned parameters, store growth/yield/peaks per run
- **Enable**: query without recompute

#### P5-04: Optional Cached Series
- **Add**: `CachedSeries` storage or caching strategy with refresh policy

#### P5-05: Frontend Data Contracts
- **Define**: response shapes for grid and overlay views, update frontend validation schemas

#### P5-06: Comparison UI — Small Multiples Grid
- **Implement**: virtualized grid layout (3-4 charts per row, `react-window`), each mini-chart shows selected metrics, Run ID and key stats per cell
- **Route**: `/analytics/compare`
- **Files to check**: `frontend/src/features/comparison/`

#### P5-07: Comparison UI — Overlay Chart
- **Implement**: single chart with color-coded series, interactive legend for toggling runs, hover tooltip showing all run values at time point
- **Color palette**: must support 20+ distinct runs

#### P5-08: Synchronized Interactions
- **Implement**: zoom on one chart → all charts zoom, pan synced, hover highlight across all charts, click legend toggles visibility across views, double-click resets zoom
- **Tech**: ECharts `connect(groupId)`

#### P5-09: Comparison Metadata Table
- **Implement**: summary table below charts (Run, Duration, metric aggregates, Status), dynamic column addition

#### P5-10: Entry Points
- **Add**: "Compare Selected" button on Runs table (bulk select), "Add to Comparison" on single-run analytics, direct URL support (`/analytics/compare?runs=P001,P002,P003`)

#### P5-11: Tests and Documentation
- **Add**: load tests for 20+ runs, integration tests for alignment modes

---

### Phase 6: Operational Context and Offline Assays

**Goal**: Integrate offline assays, instrument context, and exports that reflect real lab workflows.

#### P6-01: Offline Assay Data Model
- **Add**: assay measurement schema with method metadata and required fields

#### P6-02: Assay Ingestion Endpoints
- **Support**: CSV and manual assay entry, validate required assay metadata, link to Run

#### P6-03: Instrument Calibration Metadata
- **Add**: probe ID, calibration timestamp, coefficients, link calibration to Run and instrument
- **Record**: sensor swaps/changes as RunEvents

#### P6-04: Equipment Usage Linkage
- **Add**: equipment usage link table, associate usage with Runs, store timestamps

#### P6-05: Run Export Package
- **Implement**: "everything for run X" export bundle (zip or structured JSON) including raw, normalized, curated, events, and audit logs

#### P6-06: Tests and Documentation

---

### Phase 7: Compliance-Ready Foundations

**Goal**: Prepare for 21 CFR Part 11/GMP expectations without blocking MVP delivery.

#### P7-01: RBAC Model and Permissions
- **Define roles**: admin, steward, scientist, viewer
- **Enforce**: permission checks on metrics, curation, and export endpoints
- **Block + log**: unauthorized actions

#### P7-02: Approval Workflows
- **Add**: approval states for metric changes and curation actions, audit log integration

#### P7-03: E-Signature Hooks
- **Add**: placeholder fields for signer identity and time, define integration points for future provider

#### P7-04: Immutable Audit Logs
- **Ensure**: database constraints or append-only tables, access logging for exports and edits, logs cannot be modified/deleted via API

#### P7-05: Change Control Enforcement
- **Require**: rationale on metric changes, versioned edits for curated data

#### P7-06: Tests and Documentation

---

## 4. Feature Roadmap Items (From FEATURE_ROADMAP.md)

These are additional feature ideas organized by priority tier. Some overlap with the phase plan above; others are independent.

### Tier 1 — Immediate Priorities (Partially Covered by Phases Above)

#### Rich Metric Library Enhancements (Chunks 1.1–1.12)
- **1.1**: Extend MeasurementType with `alternative_names`, `molar_mass`, `is_timeseries`, `measurement_category`, `is_active`, `is_reviewed`
- **1.2**: Add `MetricHierarchy` junction table (parent/child metrics with priority), add `RunMetric` table (scalar non-timeseries metrics)
- **1.3**: Alembic migration for all schema changes
- **1.4**: Pydantic schemas (`MetricBase`, `MetricCreate`, `MetricUpdate`, `MetricResponse`, `MetricResolveRequest/Response` with ambiguity handling)
- **1.5**: Metrics CRUD API endpoints with soft delete, review workflow, filtering by category/search/active/reviewed
- **1.6**: `MetricResolver` service — exact match → fuzzy match (rapidfuzz, 90% threshold) → return candidates when ambiguous
- **1.7**: Metric resolution API endpoint (`POST /api/metrics/resolve`) with resolved/unresolved/ambiguous response
- **1.8**: Seed database with common bioprocess metrics (pH, DO, Temperature, Agitation, Titer, VCD, Glucose, Lactate, OUR, CER, RQ, etc.) with vendor-specific aliases
- **1.9**: Integrate MetricResolver into CSV processor — resolved columns use canonical code, ambiguous use best match + flag, unresolved auto-create with `is_reviewed=false`
- **1.10**: Frontend metrics API client
- **1.11**: Metrics list page (`/data-library/metrics`) with category grouping, search, detail panel
- **1.12**: Metric create/edit form, alternative names editor, sub-metrics editor (drag-to-reorder)

#### Multi-Run Comparison (Chunks 2.1–2.11)
- **2.1**: Bulk data endpoint (`POST /api/data/bulk`)
- **2.2–2.3**: Comparison page layout and toolbar
- **2.4**: Small multiples grid (virtualized)
- **2.5**: Overlay chart with color palette for 20+ runs
- **2.6**: Synchronized zoom/pan/hover via ECharts connect
- **2.7**: Run selector modal
- **2.8**: Comparison metadata table
- **2.9**: URL-based state management for sharing
- **2.10**: Export and share functionality
- **2.11**: Summary statistics endpoint (aggregations per run)

### Tier 2 — Enhanced Analytics

- **Dynamic Column Addition**: add any metric column to runs table with aggregation options (Mean, Max, Min, Last, First) — low complexity, AG-Grid already supports this
- **Event/Observation Annotations**: overlay images, notes, and event markers on time-series charts at specific timestamps
- **Experiment-Level Grouping**: organize runs into experiments with summary views and statistics

### Tier 3 — Advanced Features

- **SPC Control Charts**: X-bar, R chart, moving range, p-chart with UCL/LCL/AVG
- **Data Lineage Visualization**: visual tree showing seed train → production relationships (D3.js)
- **Custom Formula Builder**: arithmetic, aggregations, time-based functions (`time_integral()`, `derivative()`, `lag()`)

### Tier 4 — Platform Capabilities

- **Report Builder**: drag-and-drop report creation with charts, tables, commentary
- **Jupyter-style Notebooks**: Python code execution with platform data access
- **ML Models**: pre-built templates for DOE, process characterization, outlier detection
- **Downstream Process Flow Diagrams**: visual unit operation flows with mass balance tracking

---

## 5. Security Audit Findings (23 Total)

From `docs/roadmap/SECURITY_AUDIT.md` — all findings need verification.

### Critical (3)
| ID | Finding | Planned Fix Phase |
|---|---|---|
| CRIT-01 | No authentication or authorization | Pre-Phase 1 / Phase 1 |
| CRIT-02 | Hardcoded DB credentials in docker-compose.prod.yml | Immediate (marked done) |
| CRIT-03 | Absolute timestamps permanently discarded during ingestion | Phase 1 |

### High (8)
| ID | Finding | Planned Fix Phase |
|---|---|---|
| HIGH-01 | CORS overly permissive (`allow_methods=["*"]`) | Phase 1 |
| HIGH-02 | Frontend bypasses shared API client (direct fetch) | Phase 1 |
| HIGH-03 | Frontend/backend API path mismatch (e.g., `/files/upload` vs `/api/upload`) | Phase 0 |
| HIGH-04 | Metric resolution decisions not persisted | Phase 2 |
| HIGH-05 | No rate limiting on upload endpoint | Phase 1 |
| HIGH-06 | File extension validation only (no MIME check) | Phase 1 |
| HIGH-07 | Uploaded files stored without encryption | Phase 2-3 |
| HIGH-08 | Audit log infrastructure absent | Phase 1 |

### Medium (8)
| ID | Finding | Planned Fix Phase |
|---|---|---|
| MED-01 | Weak hash (SHA1 truncated to 8 chars) for fallback metric codes | Phase 2 |
| MED-02 | No HTTPS configuration in production | Phase 1 |
| MED-03 | Unit normalization not enforced | Phase 3 |
| MED-04 | No input validation on max_points parameter | Phase 1 |
| MED-05 through MED-08 | (Additional medium findings in audit doc) | Phase 2-4 |

### Low (4)
Deferred to Phase 4+. See `SECURITY_AUDIT.md` for details.

---

## 6. Cross-Cutting Concerns

### Implementation Practices (from IMPLEMENTATION_GUIDE.md)
- **Branch strategy**: stacked feature branches, ~5-7 per feature
- **Commit granularity**: one atomic commit per chunk
- **Quality gates**: lint (ruff/ESLint), type check (mypy/tsc), tests, coverage targets (80% API, 90% services, 70% hooks, 60% components)
- **Agent workflow**: one agent per logical unit, parallel when independent

### Engineering Practices (from ALL_PHASES_PLAN.md)
- Indexing and partitioning for time-series performance
- Consistent naming and schema documentation
- API versioning strategy for breaking changes
- Structured logging across ingestion stages
- Job metrics (latency, failure rate, retry counts)
- Optional background job queue for ingestion (sync first, async later)
- Storage strategy for raw files and export bundles
- Performance budgets for multi-run comparisons

### Key Design Decisions
| Decision | Choice |
|---|---|
| Run/Experiment model | Experiment parent + Run child, nullable experiment_id for MVP |
| Time model | Absolute UTC primary, relative time derived |
| Ingestion | Staged pipeline: raw → normalized → curated |
| Metric identity | Includes method/provenance qualifiers |
| Validation | Quality + plausibility (rate-of-change, sensor freeze, etc.) |
| Event annotations | First-class for alignment |
| Auth strategy | Admin-first, add roles later |
| Chart library | ECharts (already in use, supports connect() for sync) |
| Grid virtualization | react-window |
| State management | @tanstack/react-query |
| Fuzzy matching | rapidfuzz |
| Sub-metric storage | Junction table (not JSONB) |
| Metric deletion | Soft delete (is_active flag) |
| Unknown metrics | Auto-create + review flag |

---

## 7. Document Inventory (What This Replaces)

This master plan consolidates the following 40 files:

**Top-level docs (5)**:
- `ARCHITECTURE_REVIEW.md` — principal engineer architecture review
- `ARCHITECTURE_REVIEW_ROADMAP_ALIGNMENT.md` — gap analysis between review and roadmap
- `ARCHITECTURE_SUBJECT_MATTER_OVERVIEW.md` — domain context
- `FEATURE_ROADMAP.md` — detailed feature specs with implementation chunks (2,100 lines)
- `IMPLEMENTATION_GUIDE.md` — branch strategy, agent workflow, commit practices

**Roadmap docs (7)**:
- `roadmap/ALL_PHASES_PLAN.md` — multi-phase overview
- `roadmap/ARCHITECTURE_ROADMAP.md` — consolidated architectural decisions
- `roadmap/SECURITY_AUDIT.md` — 23-finding security review (989 lines)
- `roadmap/SECURITY_BASELINE.md` — pre-Phase 1 security requirements
- `roadmap/phase_task_checklist.md` — actionable checklist by phase

**Phase-specific docs (27)**:
- `roadmap/phase_0/` — PLAN, TODO, issues, domain-contract, time-model, api-inventory, alignment-notes, governance-notes (8 files)
- `roadmap/phase_1/` through `roadmap/phase_7/` — PLAN, TODO, issues per phase (3 files × 7 phases = 21 files, minus phase_0 already counted)

**Migration docs (1)**:
- `migration/phase1_runbook.md` — Phase 1 migration runbook

---

## 8. Implementation Status Summary

Based on the TODO files, here's what the docs claim about status:

| Phase | Claimed Status | Confidence |
|---|---|---|
| Phase 0 | All items unchecked (not started) | Low — Phase 0 docs exist but decisions may have been made informally |
| Phase 1 | All items checked (completed, PR #61) | Medium — needs code verification |
| Phase 1 Security | Most items checked | Medium — needs code verification |
| Phase 2 | All items unchecked | High — likely not started |
| Phase 3 | All items unchecked | High — likely not started |
| Phase 4 | All items unchecked | High — likely not started |
| Phase 5 | All items unchecked | High — likely not started |
| Phase 6 | All items unchecked | High — likely not started |
| Phase 7 | All items unchecked | High — likely not started |

**What the coding agent should verify**:
1. Do Experiment, Run, RunEvent, DataSource models exist in `backend/app/models/`?
2. Does Measurement have ts_utc, timezone, time_source, ts_raw fields?
3. Do run-centric API endpoints exist (`/runs/{run_id}`, `/runs/{run_id}/data`, etc.)?
4. Is there auth middleware in `backend/app/core/auth.py`?
5. Is there an `audit_logs` table/model?
6. Is there rate limiting configured?
7. Are CORS settings restricted in production?
8. Has the metric library been extended (alternative_names, is_reviewed, etc.)?
9. Does MetricHierarchy or RunMetric table exist?
10. Is there any multi-run/comparison functionality (bulk endpoints, comparison UI)?
11. Are there staging tables (MeasurementRaw, MeasurementNormalized, IngestionJob)?
12. What's the actual state of the Feature Roadmap chunks (1.1–1.12, 2.1–2.11)?
