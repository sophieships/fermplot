# Phase 4 Plan: Data Quality and Curation Actions

Purpose: implement data quality rules and curation workflows with audit trails.

## Objectives

1) Implement validation rules beyond min/max ranges.
2) Add segment-level flags (invalid/questionable).
3) Add curation actions with audit logging.
4) Ensure corrections are reversible and do not overwrite raw data.

## Inputs (Current State)

- Metrics include validation ranges only.
- No segment-level flags or curation actions exist.

## Deliverables

1) Data quality engine:
   - Rate-of-change checks
   - Sensor freeze detection
   - Warm-up artifact detection
   - Negative physics checks

2) Data model updates:
   - Quality flags on MeasurementNormalized
   - CurationAction table
   - AuditLog table (append-only)

3) APIs:
   - Endpoints to apply curation actions
   - Endpoints to retrieve flags and audit logs

## Critical Changes

- Corrections must never overwrite raw data.
- Curation actions must be stored and reversible.

## Checks and Exit Criteria

- Validation rules applied and visible in API output.
- Curation actions logged with before/after context.
- Audit log is append-only and queryable.

## Outputs and Locations

- Models: `backend/app/models`
- Services: `backend/app/services`
- APIs: `backend/app/api/endpoints`
- Docs: `docs/roadmap/phase_4`
