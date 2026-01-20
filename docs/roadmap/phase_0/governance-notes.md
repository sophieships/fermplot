# Governance Notes (Phase 0)

Purpose: define admin-first governance with audit-ready foundations without
full GMP or Part 11 requirements.

## Admin-First Principle

- All operations are performed by an admin role in MVP.
- Authentication is required (per security baseline); authorization/roles are
  deferred, but auditability is required now.

## Admin-Only Actions (MVP)

- Approve or reject new metric definitions.
- Edit metric mappings and aliases.
- Override unit mappings and conversions.
- Mark data segments as invalid or questionable.
- Attach deviation notes and annotations.

## Auditability Requirements (Now)

Minimum audit log fields:
- actor_id (admin for MVP)
- action_type (create/update/delete/approve/flag)
- target_type (metric, run, measurement, event)
- target_id
- timestamp_utc
- before_value (optional)
- after_value (optional)
- rationale (optional)

Required behaviors:
- Audit records are append-only.
- Raw data is immutable.
- Corrections create new records or flags rather than overwriting.

## Deferred Compliance Features (Later)

- Role-based access control (RBAC).
- E-signatures and approval workflows.
- Strict validation for Part 11.
- Formal change control.

## Curation Actions

Required for scientific validity:
- Mark bad segments or values.
- Attach notes for calibration artifacts or sensor swaps.
- Re-map metrics when method or meaning differs.

These actions must be recorded and reversible.

## Retention and Export

Minimal requirements:
- Store raw files and raw parsed rows.
- Export "everything for run X" including raw, normalized, curated, and events.
