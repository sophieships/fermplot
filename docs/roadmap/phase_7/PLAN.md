# Phase 7 Plan: Compliance-Ready Foundations

Purpose: prepare the platform for Part 11/GMP expectations without blocking
MVP delivery. This phase formalizes governance and audit controls.

## Objectives

1) Implement RBAC and permission scopes.
2) Add approval workflows and e-signature capability (future-ready).
3) Enforce immutable audit logs and access trails.
4) Formalize change control for metrics and data edits.

## Inputs (Current State)

- Admin-first governance with audit logging and curation actions.
- No RBAC or signature workflows.

## Deliverables

1) RBAC:
   - Roles and permissions defined (admin, steward, scientist, viewer).
   - Permission checks on sensitive actions.

2) Approval workflows:
   - Approve metric changes and curation actions.
   - E-signature placeholder or integration hooks.

3) Audit and access trails:
   - Immutable audit log storage.
   - Access log of data exports and edits.

4) Change control:
   - Versioned metric definitions.
   - Recorded rationales for edits.

## Critical Changes

- Audit log must be immutable and protected.
- Permissions must be enforced across all critical endpoints.

## Checks and Exit Criteria

- RBAC enforced for sensitive operations.
- Approval workflows are auditable.
- Audit logs meet compliance readiness requirements.

## Outputs and Locations

- Auth: `backend/app/core` and `backend/app/api`
- Models: `backend/app/models`
- Docs: `docs/roadmap/phase_7`
