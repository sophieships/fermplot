# Phase 0 Issues (Linear-Ready)

Purpose: break Phase 0 into assignable issues with clear scope and acceptance
criteria. These issues focus on decisions, documentation, and contract alignment.

## P0-01: Define Run vs Experiment Semantics

Summary:
- Establish the canonical meanings of Run and Experiment for fermPlot.

Scope:
- Choose Option A (Run-only with experiment metadata) or Option B (Experiment parent + Run child).
- Define Run lifecycle and required metadata fields.
- Decide Run start/end rules and anchor semantics.

Deliverables:
- Updated `docs/roadmap/phase_0/domain-contract.md` with final definitions.

Acceptance:
- A single, unambiguous definition of Run and Experiment exists.
- Run lifecycle states and required metadata are listed.

Dependencies:
- None.

## P0-02: Time Authority and Alignment Specification

Summary:
- Define time source precedence and relative alignment rules.

Scope:
- Decide time source precedence order (controller, historian, export, manual).
- Define required time fields and drift/DST handling policy.
- Decide alignment anchors (run start, inoculation, induction, feed start).

Deliverables:
- Updated `docs/roadmap/phase_0/time-model.md` with final rules.

Acceptance:
- Time precedence and alignment anchors are explicit.
- Required time fields are defined and documented.

Dependencies:
- P0-01 (Run semantics influence anchors).

## P0-03: API Inventory and Gap Matrix

Summary:
- Create a definitive list of implemented vs planned endpoints.

Scope:
- Enumerate backend endpoints.
- Enumerate frontend endpoint usage.
- Identify gaps and placeholders.

Deliverables:
- Updated `docs/roadmap/phase_0/api-inventory.md` with status labels.

Acceptance:
- Inventory includes all backend endpoints and frontend clients.
- Gaps are explicitly labeled as planned or deprecated.

Dependencies:
- None.

## P0-04: Frontend Alignment Notes

Summary:
- Document steps to reduce frontend/backend drift.

Scope:
- Identify direct fetch usage and reasons.
- Recommend which calls should move to `apiClient`.
- Note any naming or path inconsistencies.

Deliverables:
- Updated `docs/roadmap/phase_0/alignment-notes.md`.

Acceptance:
- Drift points are documented with recommended actions.

Dependencies:
- P0-03 (API inventory).

## P0-05: Admin-First Governance Definition

Summary:
- Define admin-only actions and auditability requirements.

Scope:
- Enumerate admin actions (metric approvals, mapping edits, data flags).
- Define minimal audit log schema fields.
- Identify deferred compliance features.

Deliverables:
- Updated `docs/roadmap/phase_0/governance-notes.md`.

Acceptance:
- Admin action list and audit log fields are documented.
- Deferred compliance scope is explicit.

Dependencies:
- None.

## P0-06: Phase 0 Review Pack

Summary:
- Bundle Phase 0 docs into a stakeholder-ready review pack.

Scope:
- Ensure all Phase 0 docs are consistent.
- Add a short “Open Questions” section to each doc if needed.

Deliverables:
- Finalized Phase 0 docs with cross-references.

Acceptance:
- All Phase 0 docs reference each other where relevant.
- No conflicts between Run semantics, time model, and governance.

Dependencies:
- P0-01, P0-02, P0-03, P0-04, P0-05.
