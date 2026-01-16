# Phase 0 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Domain Semantics

- [ ] Draft Run vs Experiment definitions (options A/B).
- [ ] Decide Run start/end rules (inoculation vs first data point).
- [ ] Define Run states and transitions.
- [ ] Enumerate required Run metadata fields.
- [ ] Identify optional metadata fields for future.

## 2) Time Model

- [ ] Define time source precedence (controller/historian/export).
- [ ] Specify conflict resolution rules and drift handling.
- [ ] Define required fields: `ts_utc`, `timezone`, `time_source`, `ts_raw`.
- [ ] Define alignment anchors and their semantics.
- [ ] Decide which anchors are required vs optional.

## 3) API Inventory

- [ ] List backend endpoints and status.
- [ ] List frontend endpoint usage in `frontend/src/lib/api/endpoints`.
- [ ] Produce a gap matrix (implemented vs planned).
- [ ] Identify placeholders to mark or remove.

## 4) Frontend Alignment

- [ ] Document where direct `fetch` is used and why.
- [ ] Note candidates to migrate to `apiClient`.
- [ ] Update docs to reflect current backend scope.

## 5) Governance Notes (Admin-First)

- [ ] Define admin-only actions for MVP.
- [ ] Define audit log minimum fields.
- [ ] Document deferred compliance features (RBAC, e-signature).

## 6) Phase 0 Outputs

- [ ] Create `domain-contract.md`.
- [ ] Create `time-model.md`.
- [ ] Create `api-inventory.md`.
- [ ] Create `alignment-notes.md`.
- [ ] Create `governance-notes.md`.

## Exit Check

- [ ] Phase 0 deliverables reviewed and approved.
