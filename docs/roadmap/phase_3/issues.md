# Phase 3 Issues (Linear-Ready)

## P3-01: Add Metric Qualifiers

Summary:
- Extend metric definitions with method/basis/wavelength fields.

Scope:
- Update MeasurementType model and schemas.
- Add migrations.

Acceptance:
- Metric qualifiers are stored and exposed via API.

Dependencies:
- Phase 2 pipeline.

## P3-02: Add Metric Versioning

Summary:
- Track metric definition changes without rewriting history.

Scope:
- Implement MetricRevision table or version fields.
- Update API to return current version and history.

Acceptance:
- Metric changes are auditable over time.

Dependencies:
- P3-01.

## P3-03: Persist Mapping Decisions

Summary:
- Store resolver outcomes per DataSource.

Scope:
- Add mapping table linking DataSource + column -> Metric.
- Use mapping table before fuzzy matching.

Acceptance:
- Same source maps consistently on reprocess.

Dependencies:
- P3-01.

## P3-04: Unit Normalization Rules

Summary:
- Enforce consistent units during normalization.

Scope:
- Add unit conversion tables or rules.
- Apply conversion in normalization stage.

Acceptance:
- Normalized units are consistent across sources.

Dependencies:
- Phase 2 normalization stage.

## P3-05: Metric Approval Workflow

Summary:
- Require admin approval for new metrics.

Scope:
- Mark auto-created metrics as unreviewed.
- Add approve/reject flow in API.

Acceptance:
- Unreviewed metrics are flagged and gated.

Dependencies:
- P3-01.

## P3-06: Tests and Docs

Summary:
- Validate qualifiers, versioning, and conversion behavior.

Scope:
- Add unit/integration tests.
- Update roadmap docs.

Acceptance:
- Tests pass and docs updated.

Dependencies:
- P3-02, P3-04, P3-05.
