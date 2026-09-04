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

## Exact conversion ratio amendment (2026-09-03)

Decided 2026-09-03 for `#690` part 2. Extends "Unit normalization" and the
2026-08-30 unit resolution amendment; the existing decisions stay in force.

`Unit.conversion_factor` and `conversion_offset` were `Numeric(15,6)` columns.
A decimal column cannot hold 5/9 or -160/9, so every Fahrenheit conversion
applied -17.777778 instead of -160/9: a bias of about 2e-7 °C written into every
stored normalized value, below any instrument but systematic, and a
representation in which exact ratios could not be expressed at all.

- From revision `unit_ratios_20260903_01` a unit's factor and offset are stored
  as reduced integer ratios: `conversion_factor_numerator /
  conversion_factor_denominator` and `conversion_offset_numerator /
  conversion_offset_denominator`, both `bigint`. The database enforces that the
  numerator and denominator of a ratio are set together, that the denominator is
  positive, and that the pair is in lowest terms. The API refuses to write a zero
  factor and the conversion service refuses to use one. A unit with no offset
  ratio has an offset of zero.
- Conversion arithmetic is exact. The source value, a binary64, is taken as the
  rational it exactly is; every step of the base-unit chain applies its factor
  and offset in rational arithmetic; the result is rounded to binary64 once.
  68 °F is exactly 20 °C, and a value converted and converted back is exactly
  itself whenever the source value is representable in the target unit.
- Legacy values were migrated exactly, not reinterpreted: a stored decimal `d`
  became `d × 10^6 / 10^6` in lowest terms, a zero factor included (0/1). A
  factor that was `0.555556` is still 0.555556 (138889/250000), not 5/9. Making
  it 5/9 is a catalog edit by a platform administrator, recorded like any other
  unit edit. `numeric` could hold `NaN` and the old API accepted one; no ratio
  can, so the revision refuses to run while such a row exists and names the unit.
- The units API returns the binary64 approximation as before
  (`conversion_factor`, `conversion_offset`) and the exact text alongside
  (`conversion_factor_exact`, `conversion_offset_exact`, e.g. `"5/9"`, `"-160/9"`,
  `"1/1000"`). An update accepts a JSON string holding a ratio (`"5/9"`) or
  decimal text (`"0.001"`), or a JSON number. A JSON number is interpreted as the
  shortest decimal that round-trips to its binary64 value, so `0.1` is 1/10 and
  never 3602879701896397/36028797018963968. A ratio whose reduced numerator or
  denominator does not fit in `bigint` is rejected with 422.
- The built-in catalog in `alembic/baseline/structural_rows.sql` defines 17 root
  units and no derived unit, so it carries no ratios today. A derived unit added
  to the built-in catalog must be added as an exact ratio.
- The value-fidelity fixture (`docs/contracts/fixtures/value-fidelity/`) seeds
  Fahrenheit as 5/9 and -160/9 and asserts converted values with binary64
  identity, no tolerance.
