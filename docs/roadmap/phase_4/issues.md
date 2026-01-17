# Phase 4 Issues (Linear-Ready)

## P4-01: Implement Data Quality Rules Engine

Summary:
- Build validation rules beyond range checks.

Scope:
- Rate-of-change, sensor freeze, warm-up artifacts, negative physics checks.
- Apply rules during validation stage.

Acceptance:
- Rules produce flags on normalized data.

Dependencies:
- Phase 2 pipeline.

## P4-02: Add Quality Flags to Normalized Data

Summary:
- Store validation results for each measurement.

Scope:
- Add fields for quality status and reasons.

Acceptance:
- Flags are persisted and retrievable.

Dependencies:
- P4-01.

## P4-03: Add CurationAction Table

Summary:
- Record manual corrections and annotations.

Scope:
- Action types: mark invalid, remap metric, add deviation note.
- Store before/after context.

Acceptance:
- Actions are stored and linked to Run.

Dependencies:
- P4-02.

## P4-04: Add AuditLog Table

Summary:
- Append-only log of actions for audit readiness.

Scope:
- Log actor, action, target, timestamp, before/after.

Acceptance:
- All curation actions emit audit entries.

Dependencies:
- P4-03.

## P4-05: Curation APIs

Summary:
- Provide endpoints for applying and reviewing curation actions.

Scope:
- Apply curation actions.
- Fetch action history and audit log.

Acceptance:
- Admin can create and view curation actions via API.

Dependencies:
- P4-03, P4-04.

## P4-06: Tests and Docs

Summary:
- Validate rules and curation workflows.

Scope:
- Unit/integration tests.
- Update phase docs.

Acceptance:
- Tests pass and docs updated.

Dependencies:
- P4-05.
