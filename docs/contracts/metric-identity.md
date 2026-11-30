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
- Every metric edit writes a revision snapshot before the change is applied. The snapshot
  holds the sub-metric links (child code and priority), so a hierarchy-only edit shows what
  changed.
- The metric seed (`db/seeds/runner.py`, run at every container start) inserts the seeded
  metrics that are missing and never changes one that exists, so a restart keeps an
  administrator's edit. A change to an existing seeded metric ships as an Alembic revision
  in plain SQL, with no `app` import, that writes the metric and its `metric_revisions`
  row. On an empty database that revision finds no row, and the seed then inserts the
  current values.
- `#188` must reuse this revision mechanism instead of introducing a second `MetricVersion` system.

### Historical references

- Historical measurement rows continue pointing at the current `MeasurementType` identity in v1.
- Every observation, a manual assay result included, records the metric's `current_version`
  at the time of the write as `measurement_type_version`; no request names it.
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

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation. The
delivered behavior is described in the "Unit resolution delivery amendment
(2026-09-04)" below; this section states the decisions it implements.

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

## Unit resolution delivery amendment (2026-09-04)

Delivered for `#634` and `#637` by revision `unit_resolution_20260904_01`. It
states how the 2026-08-30 unit resolution amendment above is implemented; it
changes none of those decisions.

### The resolution service and its alias table

`app/services/unit_resolution.py` is the one service. It takes the supplied
symbol text and returns the state, the resolved `Unit`, and the text as supplied.
Every write path that carries a unit calls it: time-series column mapping,
operator mapping edits, assay CSV ingestion, and the manual assay-result API. No
path keeps its own symbol dictionary.

Matching is against `units.symbol` and the `unit_aliases` table, which pairs one
alias text with one unit. A catalog symbol outranks an alias, so an alias cannot
shadow a real unit. Two normalizations apply to the supplied text and to nothing
else: surrounding whitespace is trimmed, and the micro sign U+00B5 is folded onto
the Greek small letter mu U+03BC, so `µg/L` and `μg/L` are one symbol. Case is
never folded: `mS` and `ms`, `Pa` and `pA`, `RPM` and `rpm` are different
symbols, and a spelling that should match is added as an alias.

### Where the state is persisted

`metric_mappings.unit_resolution` and `measurements_normalized.unit_resolution`
hold one of `absent`, `absent_default`, `resolved`, `explicit_unresolved`,
`incompatible`, under a database CHECK; the mapping's CHECK admits only the first
four, because `incompatible` is a normalized row's record of a refused conversion.
The first, third and fourth are the three
outcomes the 2026-08-30 amendment names. The other two are the ingestion policy's
record of what was done with an outcome, and only a normalized row can hold the
second of them: `absent_default` says the metric's default unit was adopted
because the source supplied no unit at all, and the row also carries
`norm_metadata.unit_assumption = "metric_default"`; `incompatible` says the
resolved unit shares no base-unit root with the metric's canonical unit.
`metric_mappings.unit_symbol_raw` keeps the unit text the file states, trimmed of
surrounding whitespace and then cut to the column's 50 characters, and is NULL exactly
when that text is blank. Every reader keeps it this way (`stated_unit`). The cut can
change the unit: `C`, 49 spaces and `K` becomes `C` and
spaces, which trims to `C`. So a channel binds a stated unit that reaches 50 characters
as `explicit_unresolved`, whether it was cut or not (`UnitResolver.resolve_stated`,
which the preview, normalisation and unit evidence all read it through). It is never
`resolved` and never `absent`, so neither a metric default nor a channel rule's unit
replaces it: without a rule its rows are withheld as unresolved, and under a metric
rule the read is refused as a unit the catalogue does not hold (`source-profiles.md`).
A unit a person declares on such a mapping is recorded as the mapping's, not the
header's.

An `explicit_unresolved` column keeps `unit_id` NULL on both the mapping and its
normalized rows, keeps `original_unit_id` NULL, keeps the original value, and is
`quality = 'suspect'`. An `incompatible` row keeps the unit and the value the
source reported, in both `unit_id` and `original_unit_id`, is `quality =
'suspect'`, and records `norm_metadata.code = "unit_incompatible"`. Neither is
curated into `measurements`, so neither ever enters a canonical plot row. The
normalize step counts both per column and says which of the two each column is;
the counts reach the reader as one `unit_unresolved` warning on
`GET /runs/{id}/data`, whose detail entries carry a `reason` of `unresolved` or
`incompatible`, and as a job warning per reason on `GET /ingestions/{job_id}`.
`MetricMappingRead` serves the state and the supplied symbol for a review screen
that does not exist yet; no UI reads them today. Naming a unit through the
metric-mapping API records `resolved` and the chosen unit; the rows already
written keep their state until the data source is reprocessed, which is when
normalization runs again.

`original_unit_id` is the resolved source unit or NULL. It is never a substituted
default. Whenever a metric default is adopted in place of a unit the source did
not supply, the row records `norm_metadata.unit_assumption = "metric_default"`,
whichever absent state its mapping holds.

Revision `unit_resolution_20260904_01` reconstructs a mapping's state from its
column header, in the same transaction that seeds the aliases: the header's first
parenthetical, which is the one ingestion reads, becomes `unit_symbol_raw` and is
resolved against the catalog and the aliases under the same key rule. A confirmed
mapping that carries a unit keeps it and is `resolved`: a technician's choice is
itself a resolution, and nothing could restore a unit the revision erased. Every
other mapping follows the header. A symbol that resolves is `resolved` and keeps
the unit the mapping carries, or adopts the header's unit when it carries none; a
symbol that resolves to nothing is `explicit_unresolved` and drops the unit, which
is the substitution `#634` records; a header with no parenthetical is
`absent_default` when the mapping carries a unit and `absent` when it does not.
Nothing re-resolves a mapping at ingestion time: the header did not change, so an
operator's chosen unit is never revisited.

Every normalized row written before the revision takes the state of the mapping
that produced it; its own columns cannot tell a converted row from a substituted
one. The revision changes no value, no `unit_id` and no curated row, so a legacy
row labelled `explicit_unresolved` keeps the unit and the curated measurement the
old pipeline gave it until its data source is reprocessed. That reprocess is the
repair.

### Dimensional compatibility

Two units are compatible exactly when their `base_unit` chains reach the same
root, which is the condition under which the conversion service is defined.
`Unit.unit_type` stays an informational label. Compatibility is checked before
any conversion runs; an incompatible pair is refused, never converted and then
flagged. A refused time-series row keeps its source unit and value, is `suspect`,
holds the `incompatible` state, and is not curated: a reading on another
dimension is not a reading of that metric.

Time-series ingestion reads a metric's canonical unit through
`UnitResolver.canonical_unit`, as the assay path does, and converts each row to
it. A metric with no default unit has no canonical unit, so its rows keep the
resolved source unit and value with no conversion. A `default_unit_id` the
catalogue no longer holds leaves the row in its source unit, `suspect`, with
`norm_metadata.unit_normalization_error` naming it; the job does not fail. A
stored row keeps its unit until its data source is reprocessed.

A converted row records `norm_metadata.conversion_rule`, the ratios applied on
both chains as text (`"°F[5/9,-160/9]>°C|°C"`), so a later correction to a unit's
ratios can find the rows the old rule produced.

### Assay dimensions and canonical values

A `MeasurementType`'s canonical unit is its `default_unit_id`, and its dimension
is that unit's root. On every assay write, a unit whose root differs from the
canonical unit's root is refused with the row-scoped code
`assay_unit_incompatible`, naming the row, analyte, unit, and canonical unit. The
CSV path validates every parsed row before it writes a sample or a result, so a
file with one bad row leaves the run untouched; the manual API returns 422 with
the same code. A metric with no default unit accepts any unit and normalizes
nothing.

`assay_results.canonical_value_numeric` and `canonical_unit_id` hold the value in
the analyte's canonical unit beside the reported `value_numeric` and `unit_id`,
which are never overwritten. The database keeps the two canonical fields set or
unset together.

`assay_results.censoring` marks a `value_numeric` that is an analyser's reporting
bound, not a measured value: `left` when the true value is below it (`< 10.04`),
`right` when it is above it (`> 0.264`), and NULL for a measured value. The check
`chk_assay_results_censoring` allows a non-null `censoring` only on a row that holds a
`value_numeric` and does not project a curated measurement (`measurement_id` NULL): a
measurement has no censoring, and its channel would read the same observation as
exact. The bound converts to the canonical value like any other value. The Cedex Bio
HT, Vi-CELL XR and NucleoView readers and a samples target's analyte cells write it
(`source-interpretation.md`); every other way an assay result is written leaves it NULL. A
censored result is stored, and the assay read APIs return it with its `censoring`, but
it is never used as a number: run reads, run exports and input resolution withhold it
under `result_censored` (`run-data.md`, `scientific-specifications.md`). A run read
returns it apart from the eligible results, so a plot draws it at its bound with the
open censored marker. Wherever an assay value is shown as text, a censored one is its
bound behind the sign, `< 10.04` or `> 0.264`, in the same number format as a measured
value. The run export's `assays.csv` carries `censoring` (`left`, `right` or empty)
beside the reported value.

The assay read APIs return both, plus `canonical_status`, which separates the
reasons a canonical value can be missing: `canonical_unit_missing` when the analyte
defines none, `no_value` when the result is not numeric, and `unconvertible` when
one was expected and could not be produced. Only the last is a defect, and only
its results are excluded from the overlay for being one. A run read withholds a
`canonical_unit_missing` result and counts it under the same code, so it is stored
and not plotted until its analyte has a canonical unit. A write now refuses an
incompatible unit outright, so `unconvertible` can only describe a row written
before this revision.

Every assay point is drawn at its canonical value, only on a panel whose axis
states its canonical unit symbol. On any other panel the point is
excluded and counted under its own reason — a different unit, or no unit reported
at all — because drawing a reported `1000 mg/L` on a `g/L` axis is the defect
`#637` names, and a canonical `1 g/L` on an axis labelled `RPM` is the same
defect. Symbols are compared after the display normalisation only, so a result
reporting the dimensionless `1` is not drawn on an axis that states no unit. That
is a comparison of unit symbols, not a conversion: no conversion happens in the
frontend.

The built-in metric catalog sets no `default_unit_id`, so until a platform
administrator gives an analyte a canonical unit, its assay results are
`canonical_unit_missing` and the dimension check has nothing to check against.

## Scientific series identity amendment (2026-08-30)

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation.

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
path's code-to-id resolution in `metric_filter` and `stored_channel_statement`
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
  positive, and that the pair is in lowest terms. A factor is positive: the
  database refuses a zero or negative factor numerator (`chk_units_factor_ratio`),
  because a negative factor reverses every ordering a conversion carries (a
  censored `< 10.04` becomes a bound on the wrong side, a minimum a maximum) and a
  zero factor maps every value to the offset. The units API refuses such a factor
  with `422 {"code": "conversion_factor_not_positive", "field": "conversion_factor"}`
  and writes nothing, and the conversion service refuses a zero factor. A unit
  with no offset ratio has an offset of zero.
- Conversion arithmetic is exact. The source value, a binary64, is taken as the
  rational it exactly is; every step of the base-unit chain applies its factor
  and offset in rational arithmetic; the result is rounded to binary64 once.
  68 °F is exactly 20 °C, and a value converted and converted back is exactly
  itself whenever the source value is representable in the target unit.
- Legacy values were migrated exactly, not reinterpreted: a stored decimal `d`
  became `d × 10^6 / 10^6` in lowest terms, a zero factor included (0/1); the
  later revision `positive_unit_factor_20261119_01` does not run while a unit
  holds a factor that is not positive, and names the unit. A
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


## Unit-series delivery amendment (2026-09-05)

Retained selection partitions every count, rank, bucket, cadence and gap window
by run, metric and stored unit, including a distinct no-unit population. A read
never converts or merges these populations. Normalized values already converted
during ingestion share their stored canonical unit and therefore one population.

Run-data variables expose a stable `series_id` encoding metric, unit and run-relative
frame within their parent run. Comparison IDs additionally encode the run and the
alignment frame/anchor. A metric can return multiple series. Run data reports
`unit_mismatch` with the affected metrics, unit populations and undecimated point
count. Both layouts draw those populations on their own unit axes. Comparison Warn
uses separate unit panels; Strict excludes populations outside the selected axis
and names them. Summary cells remain scoped to the majority-unit panel. No client
converts numeric values.

The current Measurement schema records no instrument/channel/replicate identity.
Adding those distinctions requires explicit persisted fields and an extension of
the series key; this delivery neither infers them from filenames nor silently
merges future recorded distinctions. The value-fidelity fixture gains only the
new series identity fields; its numeric and timing oracle is unchanged.
## Unit-resolution visibility (2026-09-05)

`GET /data/normalized` exposes each stored point's persisted `unit_resolution`. It
describes the generation that produced the point, including default-unit assumptions;
it is not recomputed from a mapping that may have been edited afterward. A column whose
conversion was refused has no stored point; the mapping API reports it.

The mapping review interface consumes `unit_resolution` and `unit_symbol_raw`
from the mapping API. It distinguishes resolved units, absent assignments,
metric-default assumptions and explicitly unresolved symbols, and shows the
original file symbol independently of the resolved unit. The mapping stores the unit's
origin alongside its unit ID. Selecting a unit on the mapping records an operator
choice, even when it names the same unit as the header or metric default. A curation
remap records the origin in its audit snapshot and restores it on reversal. For older
snapshots, a pre-remap mapping or curation audit can establish an operator's unit
choice. If an earlier reversal lacks an origin, recovery follows its audit link
to the reversed remap and looks for the choice that remap replaced. Matching
generation evidence or a header that still resolves to the saved unit can
establish a header origin. A saved default or profile declaration keeps its
origin. Any remaining ambiguous unit is cleared and returned to unit review.
Edits and confirmations take effect in data and plots after the source is reprocessed.

## Historical canonical adoption amendment (2026-09-05)

A reviewed operational plan may adopt global canonical units and repair historical
assays in one transaction, preserving reported values, sample identities and source
lineage. Each changed run advances its data revision with a workspace-scoped audit;
catalog changes retain metric revision history and a global audit. Repeating the
same plan is a no-op. A numeric assay without convertible reported provenance
refuses adoption rather than silently disappearing from canonical views.

The legacy corpus writer's source-owned `synthetic_csv` assay records stored the
original `column_name` and `synthetic: true` but omitted their reported-unit foreign
key. For those records only, an explicit unit in the retained header may recover
the missing reported-unit ID through the ingestion header parser and unit resolver.
The repair audits recovered unit counts and before/after digests. It never infers a
reported unit from the selected canonical default. Metrics without sufficient unit
provenance may explicitly retain no canonical unit in the plan.

## Explicit native-hour result relationship (2026-09-19)

`scientific_rate_units` extends the existing Unit catalogue with exactly
`output_unit_id` (PK/FK to Unit, RESTRICT) and nullable `numerator_unit_id` (FK to Unit,
RESTRICT). Each row means the exact numerator difference per one native hour; null
numerator explicitly means inverse hours. Absence means no known rate relation.
Output is an existing root with identity transform. Numerator cannot equal output or
itself have a rate relation. Catalogue validation and serialized guarded operator/unit
writes validate these cross-row requirements. Symbols and unit_type never infer meaning.

This is semantic metadata, not a conversion edge or new conversion graph. Arbitrary
products, powers, denominator choices, rate-of-rate, alternate output conversion and
universal unit algebra are outside v1. The append-only migration creates an empty table,
changes no Unit row, and attaches the existing global catalogue-epoch statement trigger
for INSERT/UPDATE/DELETE/TRUNCATE. No separate epoch is introduced.

## Bracketed header units (2026-10-27)

A column header may write its unit in square brackets as well as parentheses: `pH [pH]`
and `OD600 [AU]` report `pH` and `AU`. The first parenthetical or bracketed text is
`unit_symbol_raw`, and metric resolution and generated metric codes drop a bracketed
unit as they drop a parenthetical one.

## Absent units are decided per metric and column (2026-10-28)

This applies the ABSENT outcome of "Unit resolution amendment (2026-08-30)". The
documented policy under which a metric's default unit may be adopted is the active
pilot plan's `absent_unit: adopt_canonical` for that metric, behind the mapping gate.
For every other metric a person decides on the column mapping, not on observations:
there is no per-observation confirmation that a metric is unitless. "Unit-resolution
visibility (2026-09-05)" stands; the run's data view lists rows withheld for a missing
unit as an exclusion and offers no review.

## Mapping unit pairing and operator edits (2026-11-07)

A CHECK on `metric_mappings` (`chk_metric_mappings_unit_resolution_unit`, revision
`mapping_unit_check_20261107_01`) ties the state to the unit: `resolved` and
`absent_default` carry a `unit_id`, and `absent` and `explicit_unresolved` carry none.
Restoring a mapping snapshot written before the state was recorded keeps the current
state when it fits the restored unit, and otherwise records `resolved` for a unit and
`absent` for none.

"An operator's chosen unit is never revisited" (2026-09-04) holds across a reprocess.
A reprocess deletes and re-resolves only the unconfirmed mappings whose
`resolution_method` is not `manual`; a confirmed or `manual` mapping is kept and reused.
An edit that changes a mapping's metric or unit records `manual` unless its body names
another method.

## Metric and unit edits are always manual (2026-11-07)

This replaces the last sentence of "Mapping unit pairing and operator edits
(2026-11-07)". An edit that changes a mapping's metric or unit records
`resolution_method = 'manual'` whatever method its body names, so a reprocess keeps it.
A method named on such an edit is ignored, not refused: neither the web client nor the
local MCP adapter sends one. An edit that changes neither the metric nor the unit
records the method its body names, and a reprocess re-resolves it unless it is
confirmed or `manual`.

## Channel rules (2026-11-15)

Normalisation binds each channel of a source in this order: a kept mapping of the source
(confirmed or `manual`); else the rule for its exact name in the source profile revision
the source pins (`data_sources.channel_rules_revision_id`, `source-profiles.md`); else
the metric resolver. A rule becomes an ordinary unconfirmed `metric_mappings` row with
`resolution_method = 'profile'`. A metric rule's row names the rule's metric and unit,
`resolved`, with confidence 100. A `profile` mapping is neither confirmed nor `manual`,
so a reprocess deletes it and normalisation writes it again from the pinned revision;
confirmed or edited, it is kept like any other. An edit cannot name `profile`, which only
normalisation writes, and an edit that moves a mapping off `profile` clears its ignore
reason.

A mapping review row (`GET /api/runs/{run_id}/metric-mappings`,
`GET /api/data-sources/{data_source_id}/metric-mappings` and each mapping write's
response) names in `source_profile` the profile and revision whose rule gives a `profile`
mapping its binding: the revision the source's rules pin names, when that revision's rule
for the column binds it to the mapping's metric and unit, or ignores it for the mapping's
reason. It is null for a mapping of any other method, and for a `profile` mapping that
the pinned revision's rule binds otherwise: from applying newer rules until a reprocess
writes them, and on a confirmed mapping, which a reprocess keeps. The review
panel offers no Confirm on an unconfirmed `profile` mapping and shows it as
"From <profile>, revision <n>" when the row names one: the binding was approved with the
revision, and a confirmed mapping is kept, so confirming would keep this binding when a
later revision changes the rule. Its metric and unit pickers stay. Picking the unit the
mapping already has offers no Confirm either; a different metric or unit records
`manual` as any edit does.

An ignore rule's row names no metric and no unit, `absent`, and records the rule's reason
in `ignore_reason` (`chk_metric_mappings_ignore_reason`: `setpoint`, `controller_output`
or `not_wanted`, only on a `profile` row with no metric and no unit). The channel keeps its
raw rows and has no normalised or curated row. An ignored channel is not unresolved: the
normalise step lists it under `ignored_columns` with its reason, never under
`unresolved_columns`, and the empty-run notice counts only unresolved mappings. The ignore
is a mapping row, not a missing one, because the mapping row is what review reads and what
a reprocess derives again: a channel with no row reads as one the resolver skipped, and
nobody could tell a reviewed "not wanted" from a channel nobody looked at.

## Quantity kind and species (2026-11-15)

A metric states what **kind** of quantity it reports. A species-specific kind also names
the **species** it describes. Both are nullable columns of `measurement_types`, edited
through a platform command that snapshots the previous values in `metric_revisions` and
advances the metric version.

These kinds require a species:

- `concentration`: amount per volume of broth.
- `amount_in_vessel`: amount in the vessel at that time.
- `cumulative_amount_delivered`: amount fed since the start of the record.
- `cumulative_amount_removed`: amount withdrawn since the start of the record.
- `cumulative_net_gas_exchange`: net amount taken up or released since the start of the record.
- `inlet_gas_fraction` and `outlet_gas_fraction`: fraction of the inlet or outlet gas.
- `volumetric_consumption_rate` and `volumetric_evolution_rate`: rate per volume of broth.
- `optical_density`: optical density of the culture as a proxy for the named species.

These kinds carry no species:

- `volume`: working volume of broth.
- `cumulative_volume_withdrawn`: broth removed by sampling since the start of the record.
- `vessel_mass` and `bottle_mass`: mass measured at the vessel or at a supply bottle.
- `density`: density of the broth.
- `cumulative_mass_delivered` and `cumulative_volume_delivered`: mass or volume of a
  solution fed since the start of the record.

`species` is the code of a row in the species catalog, such as `glucose`, `biomass` or
`argon`. An unclassified metric has neither a kind nor a species. Readers that require a
classification skip it. The database enforces this pairing and the metrics API refuses an
invalid pairing with `422 metric_species_required` or `422 metric_species_not_allowed`.
The detail carries `field: "species"` and the `quantity_kind` used for the check. An
edit checks the resulting pair, so changing a concentration to a volume also sends
`species: null`. FastAPI reports an unknown kind or malformed species on that field.

The seed classifies `od_600` as `optical_density` for `biomass` and classifies both
`base_weight` and `feed_delivered` as `cumulative_mass_delivered`. A supply bottle
that gets lighter belongs to a `bottle_mass` metric. A balance that receives decreasing
values as a delivered counter refuses them with `decreasing_counter`.

Two metrics may share a species and a kind, such as glucose by HPLC and by enzymatic
assay. Nothing in the catalogue ranks them; choosing between two that both have data in
one run is the reader's refusal.

The classification and `reported_as` are not part of the per-metric unit-evidence
fingerprint (`unit_evidence_fingerprints`), so editing them stales no channel. Ingestion
never converts with either, so stored values and their unit evidence do not depend on
them; a reader that converts with `reported_as` does so on read, and an edit of it, as of
any species row or its parts, moves the catalogue epoch. They are part of
`scientific_catalog_fingerprint` and of the `catalogue_digest` a pilot catalogue plan pins,
as every metric column is, so editing them stales every plan registration and every pinned
catalogue fingerprint.

`product` is the product mass in the vessel, concentration times volume, and falls when
broth is sampled. Its former name "Cumulative product mass" is one of its alternative
names, so a header carrying it resolves to `product`.

## Species (2026-11-27)

A **species** is one row of the `species` table (revision `species_20261127_01`): a
compound, an ion, an element, or a material with no single formula. It is platform data. A
platform admin writes it through `POST /api/species` and `PATCH /api/species/{species_code}`;
any signed-in principal reads it through `GET /api/species`. There is no delete.

- `code` is the key: the lower-case code a metric's `species` names. It never changes.
- `name` and `alternative_names` are matched trimmed and case-folded, with the code, as
  metric names are. No name belongs to two rows: a write that would give one to a second
  row is `409 species_name_taken` with the `name`. `GET /api/species?name=` returns the row
  a code or any of its names names, so `Dextrose` and `Glucose, anhydrous` find `glucose`.
- `formula` may be null: a row can exist before anyone knows its formula. A row with a
  formula states its `formula_kind`, and `core/composition.py` always reads the formula with
  it, its `charge` and its `ash_fraction`. A **molecular** formula counts the atoms of one
  molecule, and a dot joins a hydrate. An **empirical** formula gives the atoms per carbon
  atom and has exactly one carbon. `CH1.8O0.5N0.2` is 24.626 g per carbon mole as empirical
  and is refused at the token `0` as molecular; `C2H3.5O` is C2H3O5, 107.041 g/mol, as
  molecular and is refused as empirical. A formula the module cannot read is
  `422 species_formula_invalid` with its `formula`, `token`, `position` and `reason`. A
  formula and its kind change together. A row without a formula has charge 0
  (`422 species_charge_without_formula`).
- `ash_fraction` is the grams of ash in one gram of dry mass, the share the formula does
  not describe: at least 0, below 1, and only on an empirical formula
  (`422 species_ash_fraction_not_allowed`). A source that gives r grams of ash per gram of
  ash-free mass is stored as r / (1 + r).
- `carbon_fraction` and `nitrogen_fraction` are grams per gram, for a material with no
  formula such as yeast extract. A row has a formula or fractions, never both
  (`species_formula_with_fractions`). Either fraction may be absent, they sum to at most 1
  (`species_fractions_above_one`),
  and `fraction_source` names where they came from, which a row without fractions does not
  have (`species_fraction_source_mismatch`).
- `inchikey` is the standard InChIKey and `pubchem_cid` the PubChem compound identifier.
  Each belongs to one row (`409 species_inchikey_taken`, `409 species_pubchem_cid_taken`).
  A CAS number is not stored: one compound carries several.
- `used_by_cells` is `yes`, `no` or `not_known` (the default): whether the cells use the
  ingredient up.
- `gives` (table `species_parts`) lists each species the row gives and the moles of it in
  one mole of the row: glucose monohydrate gives 1 glucose and 1 water, magnesium sulfate
  heptahydrate 1 magnesium, 1 sulfate and 7 water. A list replaces the row's parts. Only a
  row with a formula gives parts (`422 species_parts_without_formula`); each part is
  another row with a formula, and no part carries more of an element other than H and O
  than the row holds (`422 species_part_is_itself`, `species_part_unknown`,
  `species_part_without_formula`, `species_part_exceeds_ingredient`, each with the `part`).
  The parts add up to the row: for every element, the row's formula holds the sum over its
  parts of moles times the part's count, and the row's charge is the sum of moles times
  each part's charge, both within 1e-9. A row that breaks this is
  `422 species_parts_unbalanced`, naming the row in `species` and the first element that
  differs, or `charge`, in `element`. An edit of a part's formula or charge is checked
  against every row that gives it, and refused the same way naming the first such row.
  An edit that would leave a row that gives this one unreadable, by removing this
  formula or by changing it to more than that row holds, is `409 species_formula_in_use`
  naming the first such row.

Derived numbers are never stored. A read computes `molar_mass` (grams per mole, per carbon
mole for an empirical formula, over the share of dry mass the formula describes),
`degree_of_reduction` (per mole, null for a formula with an element outside the
composition module's valences) and each part's `grams_per_gram` from the formulas.

A write runs as a platform command under the `species_catalog` advisory lock. An edit
records the previous state in `species_revisions` (revision
`species_revisions_20261127_01`) and advances `version`; each create and
edit through the API writes one audit row with target `species`, and a seeded row has
none. An edit that changes nothing writes nothing. Every write to `species` or
`species_parts`, from the API, the seed or SQL, moves the catalogue epoch, as a metric or
unit write does.

**A metric's species.** `measurement_types.species` is a foreign key to `species.code`
(`ON DELETE RESTRICT`). The metrics API refuses a code with no row with
`422 metric_species_unknown`, whose detail carries `field` and the `species`.
`reported_as` is the species a metric's values are expressed as when that is not its
species: an analyser that reports ammonia "as N" has species `ammonia` and `reported_as`
`nitrogen`. It is a key of `species` too, and only a metric with a different species has
one (`chk_measurement_types_reported_as`, `422 metric_reported_as_not_allowed`). The
conversion is the ratio of the two formulas, computed where a reader needs it; a reader
refuses a metric whose species or basis has no formula. A metric has no molar mass: the
formula of its species is the one place for it.

**The seed and how a row reaches a deployed database.** `app/db/seeds/species.csv` holds
the seeded rows. Revision `species_20261127_01` inserted the 53 rows it held then, and a
row named by its code, with no formula, for any other species a metric named. After that,
`python -m app.db.seeds.runner metrics`, which the backend runs at every start and every
test template runs once, inserts each row of the file whose code the table lacks, before
the metrics, parts after the rows they give, through the same checks and under the same
lock as an API write. It never changes a row that exists, so an admin's edit stays. A row
the checks refuse, such as one whose name an admin has since given another row, fails the
command: it prints every refused row with its code and reason, inserts no species and no
metric, and exits non-zero, and the backend does not start until a platform admin resolves
the clash. A new seed
row therefore reaches a deployed database at its next deploy with no migration; a
correction to a seeded row that exists is a platform-admin edit. The file's
`record_molar_mass` is the mass the structure record prints; the seed test checks the
formula against it, and it is not stored.

The seed holds a row for every species code a seeded metric names, the formulas of the
products and substrates a balance counts, and the salts, hydrates and acids of a defined
medium with the ions and water they give. A seeded metric keeps its code, and the exact
name is an alternative name: `glucose` is D-glucose (PubChem 5793), `glutamine`
L-glutamine (5961), `penicillin` benzylpenicillin (5904); `glutamate` and `lactate` are the
ions L-glutamate (5460299) and L-lactate (5460161), as `acetate` is C2H3O2 with charge
-1. `nitrogen` is the element, `N`, 14.007 g/mol, the basis of `total_nitrogen`; the gas
N2 is `dinitrogen`. `amino_acids`, `product` and `viable_cells` have no formula.

`biomass` is `CH1.8O0.5N0.2`, empirical, with an ash fraction of 0.05/1.05 = 0.0476: 25.858 g
per carbon mole and 0.4645 g of carbon per gram of dry mass. It is a default, not a
measurement of any strain.

## Mapping review source context (2026-11-16)

`source_data_context` on a mapping review row (`GET /api/runs/{run_id}/metric-mappings`,
`GET /api/data-sources/{data_source_id}/metric-mappings`) summarises the channel rows
(`measurement_channels`) of the mapping's source and column, as ingestion stored them and
before point overrides:

- `raw_count` is the number of stored points of the column, every chunk counted. A cell
  normalisation did not keep is not counted. A column with no channel row (an ignored
  channel, a column with no metric, a unit that did not resolve) reports `raw_count: null`,
  no range and no samples: its file cells exist but none is stored, so `0` would read as an
  empty column. The review panel shows `—` for it.
- `time_hours_min` and `time_hours_max` are the column's first and last elapsed hours on
  the current time basis.
- `value_numeric_min`, `value_numeric_max` and each sample's `value_numeric` are finite
  values as the source reported them: the stored source values where the source unit
  differs from the canonical unit, else the stored values. A point with no finite value
  reports `null`, and so does every point of a channel row whose source unit differs and
  that holds no source values (measurement-rw, "Source values and the mapping on a
  channel row").
- `unit_raw_values` and each sample's `unit_raw` give the symbol of the resolved source
  unit, none when the source gave no unit. The text the file wrote is the mapping's
  `unit_symbol_raw`.
- `sample_values` are the first five points of the column's first chunk, in source-row
  order. A sample carries no source text: channel rows hold none.

The remap audit's `affected_counts` counts the same points: `raw_rows` every stored point
of the mapping's column and `curated_rows` those normalised by the mapping itself. Both are
`0` for a column with no channel row, since an audit snapshot counts stored points.
