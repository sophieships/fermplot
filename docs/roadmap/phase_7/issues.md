# Phase 7 Issues (Linear-Ready)

## P7-01: RBAC Model and Permissions

Summary:
- Define roles and enforce permissions for sensitive actions.

Scope:
- Roles: admin, steward, scientist, viewer.
- Permission checks in metrics, curation, and export endpoints.

Acceptance:
- Unauthorized actions are blocked and logged.

Dependencies:
- Phase 4 curation actions.

## P7-02: Approval Workflows

Summary:
- Add approval states for metric changes and curation actions.

Scope:
- Approval status fields.
- Audit log integration.

Acceptance:
- Approval history is queryable.

Dependencies:
- P7-01.

## P7-03: E-Signature Hooks

Summary:
- Prepare for electronic signatures without full implementation.

Scope:
- Add placeholder fields for signer identity and time.
- Define integration points for future e-signature provider.

Acceptance:
- Schema supports future signature integration.

Dependencies:
- P7-02.

## P7-04: Immutable Audit Logs

Summary:
- Ensure audit logs are append-only and protected.

Scope:
- Database constraints or append-only tables.
- Access logging for exports and edits.

Acceptance:
- Logs cannot be modified or deleted via API.

Dependencies:
- Phase 4 audit log.

## P7-05: Change Control Enforcement

Summary:
- Require rationale and versioned edits for critical changes.

Scope:
- Enforce rationale on metric changes.
- Versioned edits for curated data.

Acceptance:
- All critical edits have a recorded rationale.

Dependencies:
- P7-02.

## P7-06: Tests and Docs

Summary:
- Validate RBAC and approval workflows.

Scope:
- Tests for permission boundaries.
- Update compliance readiness documentation.

Acceptance:
- Tests pass and docs updated.

Dependencies:
- P7-01, P7-02, P7-04.
