# Phase 4 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Validation Rules

- [ ] Implement rate-of-change validation.
- [ ] Implement sensor freeze detection.
- [ ] Implement warm-up artifact detection.
- [ ] Implement negative physics checks.

## 2) Data Model

- [ ] Add quality flags to MeasurementNormalized.
- [ ] Add CurationAction table.
- [ ] Add AuditLog table (append-only).

## 3) APIs

- [ ] Endpoint to apply curation actions.
- [ ] Endpoint to fetch quality flags.
- [ ] Endpoint to query audit logs.

## 4) UI/Workflow (Admin)

- [ ] Document admin workflow for curation actions.
- [ ] Define required fields for curation actions.

## 5) Tests and Docs

- [ ] Add tests for validation rules.
- [ ] Add tests for curation actions.
- [ ] Update architecture docs.

## Exit Check

- [ ] Validation rules applied in normalization or validation stage.
- [ ] Curation actions are stored and reversible.
- [ ] Audit log is queryable.
