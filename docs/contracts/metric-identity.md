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

## Unit resolution amendment (2026-08-30)

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation;
implementation tracked by `#634` and `#637`. This section states requirements
that upcoming work must satisfy, **not** behavior the system delivers today: an
unrecognized unit symbol currently falls back to the metric's default unit and
the row stays `quality = 'good'`, and assay units are neither dimension-checked
nor normalized. Until those issues close, nothing may cite this section as
evidence of delivered behavior.

It extends "Unit normalization" above. The existing decisions stay in force: one
extended `Unit` model, no parallel conversion framework, offset-aware transforms,
and no seeded `mmHg` <-> `%DO` conversion.

### Tri-state resolution

Unit resolution for an incoming value produces exactly one of three outcomes,
and the outcome is persisted, not inferred later:

- **ABSENT** — the source supplied no unit at all. The metric's default unit may
  be adopted, but only under a documented policy, and the adoption is recorded as
  an explicit assumption on the row rather than presented as a source-supplied
  unit.
- **RESOLVED** — the supplied symbol matched an entry in the controlled alias
  table. Matching is case-sensitive: `mS` and `ms` are different symbols, and
  case folding may not be used to widen a match.
- **EXPLICIT_UNRESOLVED** — the source supplied a unit symbol and no alias
  matched it. Such a value **never** inherits the metric default and **never**
  enters a canonical plot row. It is retained for review with its original symbol
  intact; it is not silently normalized, and it is not represented as a good
  measurement in a default unit.

An unresolved symbol is a resolution failure, not a quality nuance. Marking such
a row `suspect` while still plotting it in the default unit does not satisfy this
contract.

### Dimensional validation and scope

- Dimensional compatibility is validated **before** any conversion is attempted.
  A conversion between incompatible dimensions is refused; it is never performed
  and then flagged.
- One unit-resolution service governs every write path that carries a unit:
  time-series ingestion, assay-result CSV ingestion, and manual sample and
  assay-result writes. A second, path-local unit interpretation is forbidden, as
  a second conversion framework already is.
- Every converted row persists the original value, the original unit symbol as
  supplied, and the identity and version of the conversion rule applied, so a
  later correction to a rule can be located and reprocessed.

## Scientific series identity amendment (2026-08-30)

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation;
implementation tracked by `#635`. This section states requirements that upcoming
work must satisfy, **not** current behavior: retained series are today
partitioned by `(run, metric)` alone, so rows recorded in different units
collapse into a single reduced curve.

This amendment extends metric identity to **series** identity. Metric identity
answers "which quantity is this"; series identity answers "which single plottable
sequence does this point belong to".

- The minimum series key is run + metric identity + canonical unit + coordinate
  frame. Two points that differ in any of those four components belong to
  different series, however they are labeled.
- One public metric may legitimately return **more than one** series for a run.
  Returning several series is the correct outcome for mixed-unit or mixed-frame
  data; collapsing them into one is not.
- Merging two streams into one series requires a named, versioned merge policy
  recorded with the result. There is no implicit merge, and "same metric code" is
  not itself a merge policy.
- Reduction never crosses a series identity. Bucketing, extrema selection, and
  every other step of the reduction defined in `docs/contracts/run-data.md` apply
  within one series key and never span two.

## Read-path uniqueness amendment (2026-09-02)

Metric `code` is globally unique and is not scoped to a workspace. The read
path's code-to-id resolution in `metric_filter` and `_summary_metric_reference`
depends on that uniqueness. Workspace-scoping the metric catalog requires both
call sites to resolve metric ids per workspace before filtering measurements.

The read path does not consult `is_active` or `is_reviewed`. Deactivating a
metric therefore does not hide its data, and that behavior is deliberate.
