# Phase 3 Plan: Metric Governance and Unit Normalization

Purpose: make metrics unambiguous, versionable, and consistently normalized
across data sources. This prevents silent semantic drift.

## Objectives

1) Add metric qualifiers (method, basis, wavelength, assay type).
2) Add metric versioning or revision history.
3) Enforce unit normalization during normalization stage.
4) Persist mapping decisions per DataSource.
5) Add approval workflow for new metrics.

## Inputs (Current State)

- Metrics have aliases and fuzzy matching.
- Auto-created metrics are allowed without review.
- Units are parsed but not normalized.

## Deliverables

1) Data model updates:
   - Metric qualifiers and version fields.
   - MetricRevision table (or similar).
   - Mapping table linking DataSource -> Metric.

2) Unit normalization:
   - Unit conversion rules or conversion table.
   - Normalization applied in pipeline.

3) Workflow:
   - Admin approval for newly created metrics.
   - Flag unreviewed metrics in outputs.
   - Data remains visible but flagged until reviewed.

## Critical Changes

- Metric identity must include qualifiers.
- Auto-created metrics do not become "active" without approval.

## Checks and Exit Criteria

- Metrics are versioned and qualified.
- Unit conversions are enforced before curation.
- Mapping decisions are persisted and auditable.

## Outputs and Locations

- Models: `backend/app/models`
- Services: `backend/app/services`
- Docs: `docs/roadmap/phase_3`
