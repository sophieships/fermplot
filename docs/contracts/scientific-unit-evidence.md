# Scientific source-unit evidence

Accepted implementation contract, 2026-09-05. Acquisition identity, source-unit
evidence and pilot catalogue approval are separate requirements.

New normalization generations record `norm_metadata.scientific_unit_evidence`
with schema version 1, the scientific catalogue fingerprint, actual mapping and
confirmation state, metric/version, reported/effective/canonical unit IDs and the
persisted unit-resolution state. Existing conversion-rule and default-assumption
metadata remain intact. No historical row receives this creation evidence by backfill.

`services.scientific_eligibility.measurement_ineligibility_reason` supplies the shared
SQL primary unit-exclusion reason. Readers outer-join normalization lineage and count
exclusions before reduction. It accepts matching creation evidence or an explicit
generation-pinned historical review; absent, unresolved, incompatible, assumed and
contradictory units stay ineligible. Numeric availability and quality are separate
filters and cannot decide which acquisition qualifies.

A historical review of a measurement occupies `unit_review` on the channel row that
stores its point ("Readiness reads stored channels (2026-11-16)"). It records the decision
`safe|withheld|unresolved`, metric, metric version and unit IDs, catalogue fingerprint and
the immutable repair-manifest digest. Safe reviews require the same current
catalogue and generation; withheld decisions cannot become safe through a quality
filter. Explicit dimensionless approval additionally sets `dimensionless: true` and
requires absent reported/effective units with no substituted default. Missing units
alone never establish dimensionless meaning.

Only a verified, scoped operator apply may create this review evidence. It preserves
curated corrections, checks pinned assumptions, advances affected run revisions and
stages required audit atomically. Current mapping edits or an enqueued repair cannot
approve an older generation. Replayed metadata from another normalized row does not
carry approval into a replacement generation.

The existing `scientific_catalog_fingerprint` remains unchanged: chart evidence pins
metric and unit content; the pilot validator separately freezes aliases and the full
reviewed catalogue. Changing a stored unit/metric definition invalidates creation and
safe-review evidence conservatively. These checks do not enable an unapproved pilot
metric or replace retained input and publication fences.

## Assay and concurrent-catalogue amendment (2026-09-05)

Fresh manual, uploaded and corpus assay observations record server-owned
`result_metadata.scientific_unit_evidence`. It pins the result, metric/version,
reported unit, declared canonical unit and catalogue fingerprint. The declared
canonical unit is retained even for text results with no numeric conversion.
`assay_ineligibility_reason` evaluates this meaning before numeric availability,
quality or acquisition selection. Projection aliases remain one observation.
Client metadata cannot supply either scientific evidence or historical review keys.

Normalization and assay writers compare the transactional catalogue epoch before
reading definitions and after conversion. An intervening change discards the
generation with `scientific_catalogue_changed`, eligible for bounded worker retry.
This proves which definitions were used; later edits invalidate the saved fingerprint.
It takes no epoch lock ahead of subsequent run publication locks. Commands that
publish a current scientific result instead retain the final shared epoch fence.

Historical assay reviews pin result/metric/version, reported and stored canonical
unit identities, the independently verified declared target, catalogue fingerprint
and manifest digest. Retained reported values alone cannot fabricate a canonical
value, and admitting unit meaning does not make an absent numeric value available.


## Bounded operator inventory amendment (2026-09-05)

Historical inventory partitions every stored measurement point and assay of the
workspace. Projection aliases are reconciled separately. A
manifest pins its workspace, run revision, complete pilot plan, catalogue and exact
observation evidence. Current confirmed mappings can authorize reprocessing from
verified retained bytes; they do not prove an older generation's unit meaning.

One scoped apply revalidates at most 1,000 observations under source-before-run locks,
refuses active ingestion, then publishes review metadata, one run revision and required
audit atomically behind the catalogue epoch fence. It never edits curated values,
quality or operator-confirmed mappings.
Queued repair is not a successful repair: prior unsafe values remain ineligible until
a new generation supplies valid evidence. Budgets and operator usage are documented
in `docs/ops/scientific-readiness.md`.


### Historical metric-version agreement (2026-09-05)

A channel row's metric version must be the metric's current version before any of its
points can be admitted. Historical reviews pin the channel row's metric version; a review
copied across a version change is invalid. Repair reprocesses the
source rather than rewriting an older record's version label.

## Rate admission and unchanged legacy fingerprints (2026-09-19)

The separate `scientific_rate_units` relation leaves Unit columns, the observation
fingerprint algorithm and legacy MeasurementType/Unit/UnitAlias catalogue snapshots
unchanged. An empty relation migration changes none of their bytes or the epoch.
Relation writes advance the existing global epoch, making active registrations/results
stale under existing rules; no rate exception bypasses freshness or provenance.
Creating a new inverse-hour Unit still changes fingerprints and full catalogue digests
and requires the canonical reviewed readiness/repair and plan transition. No migration
seeds catalogue facts, invents provenance or repurposes dimensionless/concentration rows.

Pilot metric approval optionally adds closed `rate_approvals` entries containing fit,
input_basis, output_unit_id and rationale. A log approval explicitly certifies ratio-scale
meaning. Plan-level optional `rate_units` pins contain output_unit_id/numerator_unit_id,
exactly the distinct approved outputs without extras or duplicates. Registration and
shared extraction compare pins to current relation rows under the existing epoch fence.
The existing plan digest includes these blocks; its expected_catalogue_digest remains
unchanged in scope. Source conversion approval and generation-pinned provenance remain
independent prerequisites. Legacy absent fields remain absent and authorize no rate
calculation.

### Rate approval units

Both fits require an approved catalog unit as input basis. A linear fit's result unit
must name that basis unit as its numerator. A log-linear fit's result unit must have a
null numerator.

## Workspace-admin unitless review (2026-10-10)

This amends the rule that only an operator apply creates review evidence: the evidence
is created only by the verified, scoped apply, which an operator command or a
workspace admin's explicit confirmation may invoke. Catalogue approval stays a separate
requirement. The admin confirms source observations for a metric that the active
operator-registered catalogue plan already approves as dimensionless; the confirmation
cannot approve a metric, and a metric without that approval is neither offered for
review nor accepted. A missing unit is never consent.

A displayed batch holds at most 1,000 curated observations. The preview pins the
existing readiness manifest; confirmation rebuilds it and uses the same bounded apply,
source-before-run locks, generation and catalogue checks, revision advance and required
audit. The review metadata and the audit row name the admin, and the audit row carries
the HTTP request identity. Values, quality, mappings and global catalogue approvals
remain unchanged. Reprocessing creates a new generation that requires its own
evidence. Stale previews must be reviewed again.

## Per-metric unit fingerprints (2026-10-14)

Creation evidence and operator reviews store a per-metric `catalogue_fingerprint`.
The digest hashes the metric fields `id`, `code`, `default_unit_id`, `data_type`,
`method`, `basis`, `wavelength`, and `assay_type`. For every unit in the
conversion tree rooted at its default unit's root, ordered by unit id, it hashes
`id`, `symbol`, `unit_type`, `conversion_factor_numerator`,
`conversion_factor_denominator`, `conversion_offset_numerator`,
`conversion_offset_denominator`, and `base_unit_id`. A metric without a default
unit includes an empty unit list. Cyclic or dangling conversion chains refuse
fingerprint calculation.

Readers compare evidence and reviews with the current fingerprint for their own
metric. Adding another metric or changing another conversion tree preserves admission.
Changing a hashed field of the metric or any unit in its tree requires fresh evidence
or review. Names, quality rules, and other fields outside these lists preserve admission.
Global catalogue fingerprints still identify descriptors, cache keys, artifact and
retained manifests, exports, backups and report publication inputs.

The migration rewrites evidence and reviews that match the current global digest
to their recorded metric's fingerprint. Already stale records retain their existing
repair path. Catalogue stale counts and workspace notices identify non-null evidence
fingerprints outside the set of current metric fingerprints.

## Mapping admission gate (2026-10-27)

Creation evidence also records `mapping_resolution_method`, the metric mapping's
`resolution_method` when the row was normalized, and for a `profile` mapping the source
profile revision its channel rule came from (`source_profile_revision_id`).
`measurement_ineligibility_reason` admits a measurement only when its evidence records
`exact`, `profile` with a `source_profile_revision_id`, or `mapping_confirmed: true`; any
other measurement with creation evidence is `mapping_unconfirmed`, for every metric. A
channel rule is a reviewed binding, approved with its preview (`source-profiles.md`), so
it needs no confirmation per source; `channel_ineligibility_reason` admits it the same
way.
The check reads the pinned evidence, never the current mapping: confirming a mapping
changes no observation until its source is reprocessed. The reason ranks after the
metric and unit lineage reasons and before every unit reason, and no historical review
overrides it. The readiness inventory never offers review admission for such a row;
reprocessing is its repair.

Only an exact catalogue match of the header, once its unit suffix is removed, is
`exact`. A single candidate at or above the fuzzy threshold binds its metric with
method `fuzzy` and waits for confirmation; several candidates leave the column unbound.

The evidence schema version stays 1. Evidence written before this amendment has no
`mapping_resolution_method` and proves no exact match: its row is admitted only when
that evidence records `mapping_confirmed: true`, and is otherwise `mapping_unconfirmed`
until a reprocess writes new evidence. No backfill adds the field. A row without
creation evidence keeps its existing reason.

Assay results have no metric mapping, so the gate does not apply to them.

## Unit origin, pH and absorbance (2026-10-27)

Each metric mapping that carries a unit records how it was bound. The origin is `header`
when the header supplied the unit, `profile` when a channel rule supplied it, `mapping`
when an operator selected it, and `metric_default` when the mapping adopted the metric's
default unit. Mappings without a unit have a null origin. Normalization creation evidence
copies header, profile, and operator origins from the mapping when it writes the
generation. It records `metric_default` only when normalization records that it
adopted the metric's current default. The reported `source_unit_id` then stays null.
Assay evidence has no `unit_origin` because the assay's file or request reports its
unit. The backfill infers a header origin when the winning catalog symbol or alias
matches the mapping's unit. A catalog symbol takes precedence over an alias. Stored
header unit text at the parser's 50-character cutoff can be truncated, so the backfill
requires shorter text to infer a header origin.
Existing evidence keeps the origin captured when its generation was written.

The catalogue holds `pH` and `AU` (absorbance, alias `OD`) as root units. Neither
converts to `1`, to `%` or to the other, so a pH value never becomes a fraction. `-` is
no alias, so a dash on a column stays unresolved. `L/min` is a root unit as well. The
migration that adds them reuses an existing root unit of the same symbol and refuses to
run while the catalogue gives one of these spellings another meaning. It sets the
canonical unit of `ph` (pH), `od_600` (AU), `airflow_lpm` (L/min), `sampled_volume`
(L), `amino_acids` (g/L) and `amino_acids_delivered` (kg) where the metric has none,
with a metric revision and version bump; a metric that already holds another unit keeps
it. A freshly seeded catalogue receives the same units from
`docs/ops/canonical-unit-plan-20261027.json`. Existing observations of these metrics
keep their evidence, which no longer matches the metric's fingerprint, until their
source is reprocessed. The new units change the global catalogue digest, so an active
pilot plan reads as stale and is registered again.

## Absent units adopt the canonical unit only by plan (2026-10-28)

A row whose source gave no unit is admitted only when the active pilot plan approves its
metric with `absent_unit: adopt_canonical`. The admission predicate reads the adopting
metrics from the same helper that returns each metric's unit-evidence fingerprint, so
every admission path sees one answer. The row must carry evidence of the current metric
version and fingerprint with `unit_origin: metric_default`, a null `source_unit_id`, the
metric's canonical unit as both effective and canonical unit, an `absent` or
`absent_default` resolution matching the normalized row, and the `metric_default` unit
assumption. The mapping gate runs first: an unconfirmed fuzzy mapping stays
`mapping_unconfirmed`. Under `absent_unit: withhold`, and for any metric the active plan
does not approve, the row keeps `reported_unit_missing`. The adopting set follows the
active registration whether or not its epoch is current; response admission refuses a
stale plan on its own. A registration stored under plan schema version 1 adopts nothing.

No approval is dimensionless any more, so no plan can make a metric eligible for the
workspace-admin unitless review. Review evidence recorded earlier keeps admitting the rows
it names while they still match it, independent of the plan. Changing a metric's `absent_unit` changes no evidence and reprocesses
nothing: the next read applies the rule. No backfill writes `unit_origin` onto rows
written before it existed, so such rows stay withheld until their source is reprocessed.

`adopt_canonical_units` replaces a metric's current canonical unit only when the plan
names that unit under `replaces`, as `canonical-unit-plan-20261027.json` does for `1` on
`ph` and `od_600`; any other current unit still refuses. This rule carries its own
`RESOLVER_VERSION` bump.

## The workspace-admin unitless review is removed (2026-10-28)

This supersedes "Workspace-admin unitless review (2026-10-10)" and the explicit
dimensionless review in the opening rules. No route, service or interface creates
review evidence for a single observation without a unit, and admission no longer reads
`dimensionless` on a review. A row whose source gave no unit is admitted only through
the mapping gate and the active plan's `absent_unit: adopt_canonical`, as "Absent units
adopt the canonical unit only by plan (2026-10-28)" states; under `withhold` a
technician declares the unit on the column mapping and reprocesses the source.

Review evidence recorded earlier with `dimensionless: true` stays on its rows as
written, but it admits nothing: such a row reads `reported_unit_missing` until its
source is reprocessed into a generation with creation evidence. No backfill rewrites
it. Operator readiness reviews keep their other rules and no longer write
`dimensionless`. The restamp treats every row whose source reported no unit the same,
whatever review it carries, since none of them is admitted under any canonical target.
The removal carries no `RESOLVER_VERSION` bump: no scientific regression case admitted
a row through the removed review.

## Analyser units (2026-11-15)

The catalogue holds every unit an analyser reader states. `cells/mL` (NucleoView, a
Cedex HiRes samples profile) converts to `10^6 cells/mL` by 1/10^6, and `mg/L` (Cedex
Bio HT) converts to `g/L` by 1/1000. `U/L` (Cedex Bio HT enzyme activity) is a root
unit. An enzyme unit counts the substrate one assay turns over under its own
conditions, so `U/L` converts neither to `AU/mL` nor to `mmol/L*hr`, although its
dimension matches the latter. `mmol/L` and `mmol/l` are aliases of `mM`, so a Bio HT
result in either is stored in `mM`. The migration that adds them reuses a row that
already means the same, keeps a `mmol/L` or `mmol/l` unit that converts to `mM` by
exactly 1 in place of the alias, and refuses to run while the catalogue gives one of
these spellings another meaning. A result in a unit of another dimension than its
metric's canonical unit, such as acetate in `mmol/L` against `g/L`, still refuses with
`assay_unit_incompatible`. The new `cells/mL` and `mg/L` change the fingerprint of every
metric whose canonical unit is in the `g/L` or `10^6 cells/mL` tree, so those metrics'
existing evidence is stale until its source is reprocessed or the row restamped.

## Readiness reads stored channels (2026-11-16)

The readiness inventory, its reviewed apply, the evidence restamp and the stale-evidence
counts read `measurement_channels` and write only there. They read and write none of
`measurements`, `measurements_normalized` and `measurements_raw`. Where an earlier
section says "row" of a measurement, readiness means a channel row or one of its points.

- A measurement observation is one stored point. A manifest names it by its source cell
  (`source_id`, `column_name`, `row_index`) and by the generation that stored it
  (`ingestion_job_id`). An assay is named by its result id. The manifest schema version is 2.
  A version 1 manifest is refused; take a new inventory.
- Every channel row belongs to a run, so every batch pins a run and its revision.
- A point's evidence digest covers the channel row's identity, metric, units, resolution
  and unit evidence; the point's time, stored value, reported value, value after point
  overrides, quality and review; the column mapping; the source and its retained file; the
  acquisition; and the catalogue and plan. A point override or a mapping edit after the
  inventory refuses the apply.
- Retained evidence admits the points of a channel (`retained_source_unit_evidence`) only
  as a whole. A channel is the rows of one ingestion job and one acquisition source
  segment. All of these must hold for every row of the channel. Its metric version is the
  current one. Its unit is the approved canonical unit. Its resolution is `resolved`. Its
  source unit is approved, and the unit symbol on its column mapping (`unit_symbol_raw`)
  still resolves to that unit through the current aliases. Every point's reported value
  converts to its stored value under the current units. The reported value is the row's
  `source_value` where the source unit differs from the canonical unit, and the stored
  value otherwise. A row that differs in unit and holds no `source_value` (written before
  #2165) proves nothing.
- A value that converts under any factor proves no conversion. Zero, NaN and the
  infinities convert to themselves whatever the factor is. So a channel whose source unit
  differs from its canonical unit must also hold at least one finite, non-zero reported
  value. A channel that fails any part of the rule is not admitted at any point, stays
  stale and needs a reprocess.
- The apply writes a measurement's review to the channel row's `unit_review` and nowhere
  else.
- A restamp judges a channel as a whole. It stamps the metric's current fingerprint on
  the channel's stale rows when each one's recorded evidence matches the row and the
  channel passes the retained-evidence rule above; a channel with no reported, effective
  or header unit keeps its rule from "The workspace-admin unitless review is removed
  (2026-10-28)". One stale row that fails keeps every stale row of its channel stale. The
  report counts the points of stale rows. A page holds whole channels of one run: it takes
  channels while they fit in 100 channel rows and 100,000 points, and always takes the
  first.
- A workspace is stale when it stores a channel row whose evidence names a fingerprint
  that no metric has now. The deployment total (`stale-count`) sums the points of such
  rows outside archived workspaces.

`measurement_ineligibility_reason` and `record_normalization_unit_evidence` stay until
ingestion stops writing the row tables. No product read uses the first one.
