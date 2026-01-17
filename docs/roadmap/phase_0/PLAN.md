# Phase 0 Plan: Domain Contracts and API Alignment

Purpose: establish stable semantics and eliminate API drift so all later phases
build on a coherent foundation. This phase is documentation, decisions, and
contract alignment; it does not require new features yet, but it may require
minor refactors to avoid divergence.

## Objectives

1) Define Run vs Experiment semantics and metadata requirements.
2) Define the time authority model and alignment anchors (t=0).
3) Produce a single source of truth for API surface (implemented vs planned).
4) Align frontend API usage with the backend contract (remove or mark placeholders).
5) Document governance decisions for admin-first MVP with audit-ready foundation.
6) Define a minimal security baseline with explicit dev-friendly auth modes.

## Inputs (Current State)

- Backend: CSV ingestion, metric resolution, data retrieval, analysis endpoints.
- Frontend: analytics views, upload flow, typed API client.
- Docs: `docs/FEATURE_ROADMAP.md`, `docs/ARCHITECTURE_REVIEW.md`,
  `docs/ARCHITECTURE_REVIEW_ROADMAP_ALIGNMENT.md`,
  `docs/ARCHITECTURE_SUBJECT_MATTER_OVERVIEW.md`,
  `docs/roadmap/ARCHITECTURE_ROADMAP.md`.

## Deliverables

1) Domain contract doc:
   - Define Run and Experiment semantics (per vessel vs campaign).
   - Required metadata fields (strain, media, setpoints, etc).
   - Start/end rules and allowed states.

2) Time model spec:
   - Time source precedence (controller, historian, file export).
   - Storage rules for `ts_utc`, `timezone`, `time_source`.
   - Alignment anchors (run start, inoculation, induction, feed start).

3) API inventory:
   - Full list of backend endpoints and status.
   - Frontend endpoint usage list.
   - Gap list (frontend placeholder vs backend implemented).

4) Alignment actions:
   - Mark placeholder endpoints in frontend as planned.
   - Remove unused endpoints or note a backlog item.
   - Ensure frontend uses shared API client where possible.

5) Admin-first governance notes:
   - Single admin role for MVP.
   - Audit log and provenance requirements (no e-signatures yet).

6) Security baseline:
   - Minimum auth requirements + dev-friendly overrides.
   - Secrets management and TLS responsibility.
   - Upload hardening and request bounds.

## Task Breakdown

### A) Domain Semantics

- Draft Run vs Experiment definition options:
  - Option A: Run-only model with experiment metadata.
  - Option B: Experiment parent + Run child (recommended).
- Define lifecycle: created -> running -> completed -> archived.
- Define required metadata:
  - strain/clone, media/feed lots, working volume, bioreactor model,
    setpoint recipe, agitation/aeration strategy, operator, deviations.
- Define what constitutes a Run start and Run end.

### B) Time Model

- Document time sources:
  - Controller time (preferred if available).
  - Historian time.
  - File export time.
- Define precedence and conflict resolution:
  - Use source priority, record offsets/drift if detected.
- Define storage rules:
  - Always store `ts_utc` and `timezone` per measurement.
  - Store `time_source` and `ts_raw` if provided.
- Define alignment anchors:
  - run_start, inoculation, induction, feed_start, harvest.
- Decide if anchors are required or optional.

### C) API Inventory and Alignment

- Enumerate backend endpoints:
  - Use the discovery script and API router listing.
- Enumerate frontend API endpoints:
  - Review `frontend/src/lib/api/endpoints`.
- Create a matrix:
  - Implemented, planned, or deprecated.
- Identify placeholder endpoints:
  - Mark with TODO comments or doc notes.

### D) Frontend Contract Alignment

- Ensure data fetching uses `apiClient` where possible.
- Document exceptions (direct fetch for multipart, etc).
- Update any frontend docs or comments to reflect the current backend scope.

### E) Governance Notes (Admin-First)

- Document admin-only flows:
  - Metric approval, mapping edits, data corrections.
- Define minimum audit log fields:
  - actor, timestamp, action, target, before/after values.
- Mark compliance features as future (RBAC, e-signature).

### F) Security Baseline (Pre-Phase 1)

- Define auth modes for dev vs prod (disabled only in dev).
- Define minimal audit logging requirements.
- Define secrets management and TLS termination expectations.
- Define upload hardening (MIME validation, rate limits).
- Define request bounds (max points, list sizes).

## Checks and Exit Criteria

- Run/Experiment semantics agreed and documented.
- Time model spec completed and approved.
- API inventory table created with status labels.
- Frontend and backend endpoint lists aligned or clearly marked.
- Admin-first governance notes documented with audit-ready requirements.

## Outputs and Locations

- Domain contract doc: `docs/roadmap/phase_0/domain-contract.md`
- Time model spec: `docs/roadmap/phase_0/time-model.md`
- API inventory: `docs/roadmap/phase_0/api-inventory.md`
- Alignment notes: `docs/roadmap/phase_0/alignment-notes.md`
- Governance notes: `docs/roadmap/phase_0/governance-notes.md`
- Security baseline: `docs/roadmap/SECURITY_BASELINE.md`

These files are created; keep them updated as Phase 0 evolves.
