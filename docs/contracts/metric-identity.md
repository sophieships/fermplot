# Metric Identity Contract

**Status:** Locked on 2026-03-22  
**Backlog references:** `#196`, `#165`, `#166`, `#168`, `#188`

## Summary

This contract defines how metrics are identified, versioned, auto-created, and normalized. It exists to stop `#165`, `#166`, and `#168` from inventing incompatible implementations.

## Decisions

### Canonical identity

- A metric is represented by one mutable `MeasurementType` row.
- The stable public identifier is the metric `code`.
- `display_name` is descriptive and is not the uniqueness key by itself.
- Qualifier fields extend identity semantics without creating a second family/version model.

### Qualifier fields

- Add qualifier fields to `MeasurementType` for method, basis, wavelength, and assay type.
- Qualifiers distinguish semantically different metrics that may share a display name.
- The uniqueness rule is:
  - `code` remains globally unique
  - qualifier fields are part of metric semantics and must be considered by resolver logic and CSV auto-creation

### Code generation

- Code generation must not rely on `display_name` alone once qualifiers exist.
- When qualifiers are present, generated codes should produce a stable slug that incorporates distinguishing fields.
- Existing codes remain valid and should not be rewritten unless an explicit migration requires it.

### Auto-created metrics

- Platform-admin catalog workflows may create `MeasurementType` rows and mark them
  unreviewed for later review.
- Ordinary workspace ingestion must never create or mutate a global
  `MeasurementType` from a private CSV header.
- An unknown workspace column remains unresolved in workspace-owned ingestion
  metadata until a platform admin promotes a definition. Raw rows remain
  reprocessable; normalized and curated rows are skipped until a global metric
  can be resolved or a technician confirms a mapping to an existing metric.
- A slug collision with an existing global metric never adopts or changes that
  metric's qualifiers, ranges, quality rules, or unit.

#### Workspace amendment (2026-07-17)

This amendment supersedes the original pre-workspace rule that allowed CSV
ingestion to auto-create unreviewed global metrics. Global codes remain unique,
and promotion continues to use the existing review/revision workflow; the
workspace ingestion path does not introduce a private `MeasurementType` family.

### Versioning strategy

- Use mutable `MeasurementType` rows plus a `MetricRevision` history table.
- Every metric edit writes a revision snapshot before the change is applied.
- `#188` must reuse this revision mechanism instead of introducing a second `MetricVersion` system.

### Historical references

- Historical measurement rows continue pointing at the current `MeasurementType` identity in v1.
- The revision history captures definition changes over time.
- If future regulatory requirements demand immutable metric-definition references on measurements, that should be a later expansion of this contract rather than a v1 blocker.

### Unit normalization

- Extend the existing `Unit` model in v1.
- Do not introduce a parallel unit-conversion system unless the existing model proves insufficient in implementation.
- Conversion logic must support offset-aware transforms.
- Do not ship a generic `mmHg ↔ %DO` seeded conversion.

## Required downstream behavior

### `#165`

- Add qualifier fields to the model, schemas, metrics API, CSV processor, and metric resolver.
- Explicitly document how resolver logic matches qualifier-aware metrics.
- Treat unknown workspace CSV columns as unresolved metadata rather than
  auto-created global catalog rows.

### `#166`

- Implement `MetricRevision` and current-version reporting using the mutable-row strategy above.
- Expose revision history without forking the canonical metric identity.

### `#168`

- Normalize values using the extended `Unit` model.
- Preserve original value and original unit alongside normalized value when conversion is applied.

### `#188`

- Treat change control as workflow around metric edits.
- Call the `#166` revision writer on apply.
- Do not introduce separate metric-version tables or duplicate history APIs.

## Non-goals

- No immutable metric-family/version graph in v1
- No second unit conversion framework in parallel with `Unit`
- No automatic backfill that rewrites existing metric codes without a targeted migration plan
