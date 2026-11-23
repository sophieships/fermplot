# Metric identity contract

This contract states how fermPlot names a metric, holds its unit and converts values
between units. It also states how a channel of a source gets its metric mapping, and
which observations one plotted series holds.

The catalog of metrics and units is platform data. A platform admin changes it through
the platform runner, `run_platform_command`. Its rules are in
`workspace-writer-inventory.md`, "Platform commands".

## Metric identity

A metric is a quantity that a lab measures on a run, such as glucose by HPLC. Each
metric is one row of `measurement_types`.

- The `code` is the stable public name of the metric. It is unique in the deployment,
  and no workspace has its own codes. Examples: `glucose`, `od_600`. Scientific
  specifications and pilot catalog plans select a metric by its UUID.
- The display name (`name`) describes the metric. Two metrics can have the same display
  name.
- Four qualifier fields tell such metrics apart: `method`, `basis`, `wavelength` and
  `assay_type`. Example: glucose by HPLC and glucose by enzymatic assay are two metrics.
- fermPlot makes the code when a platform admin creates a metric
  (`_generate_code`, `api/endpoints/metrics.py`). The code is the display name in
  lower-case snake case, then each qualifier that the admin sets. Example: "Glucose" with
  the method "HPLC" gives `glucose_method_hplc`.
- fermPlot refuses a code longer than 50 characters with `422 metric_code_too_long`, and
  a code that exists with `409`.
- A metric edit leaves `code`, `is_active` and `data_type` unchanged
  (`_PROTECTED_FIELDS`). fermPlot never rewrites an existing code.
- A metric has one row and no version graph. Each observation records the metric and a
  metric version (`measurement_type_version`). Normalization records the
  `current_version` at the time of the write. A manual assay result records the
  version that its request names, or the current one when the request names none. A
  later edit changes neither field on the observation.

Reads select observations by metric code (`stored_channel_statement`,
`services/channel_fetch.py`). That works only because the code is unique in the
deployment. These reads ignore `is_active` and `is_reviewed`, so a deactivated metric
keeps its data visible. The metric list (`GET /api/metrics`) leaves out inactive
metrics unless the request asks for them.

## Catalog changes

- Each edit of a metric stages a `metric_revisions` row that holds the definition before
  the edit (`stage_metric_revision`, `services/metric_revisions.py`). The same
  transaction increases `current_version` by one.
- The snapshot holds the sub-metric links, as child code and priority. Thus a change to
  the links alone shows in the history.
- Each edit also adds one entry to the audit trail with the definition before and after.
- `GET /api/metrics/{code}` returns the `version` of the current definition.
  `GET /api/metrics/{code}/history` returns the earlier definitions of that metric,
  newest version first.
- `DELETE /metrics/{code}` sets `is_active` to false. `POST /metrics/{code}/review` sets
  `is_reviewed` to true. Neither flag moves back.
- The metric resolver, a metric mapping edit and a sub-metric link accept only an active
  metric.

The metric seed (`db/seeds/runner.py`) runs at each container start. It inserts each
seeded metric that is missing and leaves each existing metric unchanged. Thus a restart
keeps the edit of a platform admin.

- A change to an existing seeded metric needs an Alembic revision in plain SQL, with no
  `app` import. The revision writes the metric and its `metric_revisions` row.
- On an empty database that revision finds no row. The seed then inserts the values of
  `db/seeds/metrics.py`.
- The seed gives no metric a `default_unit_id`.

## Unknown columns in workspace files

Ingestion of a workspace file never creates or changes a metric. Each reader resolves
its columns with `allow_metric_creation=False` (`core/csv_processor.py`).

- For a column with no kept mapping and no channel rule ("Channel rules"), only the
  metric resolver binds the column to a metric (`resolve_column`,
  `services/column_resolution.py`). It compares the column header, without its unit,
  with the code, the display name and the alternative names of each active metric.
- The resolver binds one exact match. With no exact match, it binds the only metric
  whose similarity score is 90 or more. Two or more such metrics bind none.
- The review slug that fermPlot makes from a header binds no metric by itself. Ingestion
  never changes the unit, the ranges or the quality rules of a metric.
- The resolver ignores the qualifier fields. Two active metrics with the same name or
  alternative name make a header ambiguous, and the column binds no metric.
- A column that binds no metric gets a metric mapping with no metric. Ingestion keeps its
  raw readings and writes no normalized or curated reading for it.
- A technician can map the column to an existing metric, or a platform admin can add a
  metric. The next reprocess then writes the readings of the column.

## Quantity kind and species

A metric states what kind of quantity it reports. For an amount, it also states the
species that the amount is of. Both are nullable columns of `measurement_types`. A
platform admin edits them as any other metric field, with a revision and a new version.

`quantity_kind` is one of:

- `concentration`: amount of a species per volume of broth;
- `amount_in_vessel`: amount of a species in the vessel at that time;
- `cumulative_amount_delivered`: amount of a species fed since the start of the record;
- `volume`: working volume of broth;
- `cumulative_volume_withdrawn`: broth removed by sampling since the start of the record.

`species` is a lower-case code that matches `^[a-z][a-z0-9_]*$`, at most 50 characters.
Examples: `glucose`, `ethanol`, `biomass`. fermPlot has no species table, and
`molar_mass` stays on the metric.

- Database checks keep the pair: each amount kind has a species, and each volume kind
  and a metric with no kind have none.
- The metrics API refuses a write that breaks the pair with `422 metric_species_required`
  or `422 metric_species_not_allowed`. The detail carries `field: "species"` and the
  `quantity_kind` of the check.
- fermPlot checks an edit against the stored half of the pair. To change a concentration
  to a volume, the request also sends `species: null`.
- A kind outside the list, or a species in the wrong form, gets the FastAPI validation
  error of that field.

A metric with no kind has no classification. That is the default and no error. A reader
that needs a classification skips such a metric. In the seed, `od_600`, `feed_delivered`,
the weights, the gas channels and the calculated metrics have no kind. `rate` is no kind.

Two metrics can share a species and a kind, such as glucose by HPLC and by enzymatic
assay. The catalog does not rank them. When both have data on one run, a reader that
needs one of them asks the caller to choose. Example: the growth suggestion answers
`metric_choice_required` with both metrics (`services/growth_suggestion_read.py`).

The classification takes no part in the unit evidence fingerprint of a metric
(`unit_evidence_fingerprints`, `services/scientific_catalog.py`). Thus an edit of it
leaves stored readings eligible. It takes part in `scientific_catalog_fingerprint` and
in the `catalogue_digest` of a pilot catalog plan. Thus an edit of it makes each plan
registration and each pinned catalog fingerprint out of date.

`product` is the product mass in the vessel, concentration times volume. It falls when a
person samples broth. "Cumulative product mass" is one of its alternative names, so a
header with that name resolves to `product`.

## Units and conversion

A unit is a root, or it names a `base_unit_id` and the ratio that converts a value to
that base unit. The value in the base unit is the value times the factor, plus the
offset. The offset lets a unit such as °F convert to °C.

- One service converts values between units (`services/unit_conversion.py`). No other
  code converts units, and no client converts numeric values.
- The catalog holds no conversion between mmHg and % of dissolved oxygen.

### Exact conversion ratios

The database holds each factor and each offset as an integer ratio:
`conversion_factor_numerator / conversion_factor_denominator` and
`conversion_offset_numerator / conversion_offset_denominator`, all `bigint`.

- Database checks keep each ratio in lowest terms with a positive denominator, with both
  parts set or both empty (`chk_units_factor_ratio`, `chk_units_offset_ratio`).
- The factor is positive. A negative factor reverses each order: a censored `< 10.04`
  becomes a bound on the wrong side, and a minimum becomes a maximum.
- A zero factor maps each value to the offset. The database refuses a factor numerator
  that is zero or negative.
- The units API refuses such a factor with `422 {"code":
  "conversion_factor_not_positive", "field": "conversion_factor"}` and writes nothing.
  The conversion service refuses a zero factor.
- A unit with no offset ratio has an offset of zero.

The arithmetic is exact. The service takes the binary64 source value as the rational
number that it is. It applies each step of both base-unit chains in rational arithmetic
and rounds to binary64 one time at the end. Example: 68 °F converts to exactly 20 °C. A
value converted and converted back is itself when the target unit can represent it.

The units API returns each ratio two ways:

- as a binary64 approximation, `conversion_factor` and `conversion_offset`;
- as exact text, `conversion_factor_exact` and `conversion_offset_exact`. Examples:
  `"5/9"`, `"-160/9"`, `"1/1000"`.

An update accepts a JSON string with a ratio (`"5/9"`) or decimal text (`"0.001"`), or a
JSON number (`parse_ratio`, `core/exact_ratio.py`). fermPlot reads a JSON number as the
shortest decimal that gives the same binary64 value. Thus `0.1` is 1/10. fermPlot
refuses with `422` a ratio whose reduced parts do not fit in `bigint`.

A platform admin adds each derived unit as an exact ratio. The value-fidelity fixture
(`docs/contracts/fixtures/value-fidelity/`) defines Fahrenheit as 5/9 and -160/9. It
compares converted values by binary64 identity, with no tolerance.

### Dimensional compatibility

Two units are compatible when their base-unit chains reach the same root
(`units_share_dimension`). `Unit.unit_type` is a label and decides nothing. Each write
path checks compatibility before it converts, and refuses an incompatible pair. No path
converts first and marks the value afterwards.

### Canonical unit

The canonical unit of a metric is its `default_unit_id`. Its dimension is the root of
that unit. Ingestion and the assay writes read it through `UnitResolver.canonical_unit`.

- Ingestion converts each time-series reading to the canonical unit.
- A metric with no canonical unit keeps the resolved source unit and value, with no
  conversion.
- A `default_unit_id` that the catalog no longer holds leaves the reading in its source
  unit and `suspect`. Its `norm_metadata.unit_normalization_error` names the missing
  unit, and the job goes on.
- A converted reading keeps the number that the source reported and its resolved source
  unit beside the converted value and unit (`original_value`, `original_unit_id`; on a
  channel row, `source_value` and `source_unit_id`).
- A converted reading records `norm_metadata.conversion_rule`: the ratios of both
  chains as text, such as `"°F[5/9,-160/9]>°C|°C"`. A later correction of a ratio can
  thus find the readings that the old ratio produced.
- A stored reading keeps its unit until a reprocess of its source.

## Rate units

`scientific_rate_units` says which unit a rate per native hour has. Example: a row can
say that g/L/h is the change of g/L in one hour.

- Each row has an `output_unit_id`, the key, and a nullable `numerator_unit_id`. Both
  refer to `units` with `RESTRICT`.
- A row means the numerator difference per one native hour. A null numerator means
  inverse hours. A unit with no row has no known rate.
- The output is an existing root unit with factor one and offset zero. The numerator
  differs from the output and has no rate row of its own (`validate_rate_units`,
  `services/scientific_rate_units.py`).
- A write to the table and an edit of a unit take the same catalog lock. Each checks
  the rate rows again before it commits.
- fermPlot never reads a rate from a unit symbol or from `unit_type`.
- The table holds no conversion. Products, powers, a rate of a rate and other unit algebra
  are outside its scope.
- A write to the table advances the catalog epoch through the same trigger as `units`.

## Unit resolution

A file gives the unit of a channel as text, such as "g/L" in the header "Glucose (g/L)".
Unit resolution turns that text into a unit of the catalog, or says why it cannot.

### The resolution service and its alias table

`services/unit_resolution.py` is the one service that resolves unit text. It returns the
state, the unit and the text as the source gave it. Each write path that carries a unit
calls it:

- time-series column mapping;
- metric mapping edits and curation remaps;
- assay file ingestion;
- the manual assay-result API.

No path keeps its own list of symbols.

The service compares the text with `units.symbol` and with `unit_aliases`, which pairs
one alias text with one unit. A catalog symbol wins over an alias, so an alias cannot
hide a unit.

- The service trims the surrounding whitespace of the text.
- It turns the micro sign U+00B5 into the Greek small letter mu U+03BC, so `µg/L` and
  `μg/L` are one symbol.
- It never folds case. `mS` and `ms`, `Pa` and `pA`, `RPM` and `rpm` are different
  symbols. A platform admin adds a spelling that must match as an alias.

A column header gives its unit in parentheses or in square brackets: `pH [pH]` and
`OD600 [AU]` give `pH` and `AU`. The first such text is the unit text of the column. The
metric resolver and code generation drop a unit in brackets as they drop one in
parentheses.

The unit text is one of three outcomes:

- `absent`: the source gave no unit text.
- `resolved`: the text matched a catalog symbol or an alias.
- `explicit_unresolved`: the source gave unit text, and nothing matched it.

An `explicit_unresolved` reading never takes the default unit of the metric. It never
enters a curated reading, so no plot or calculation uses it. It keeps the text that the
source gave. A `suspect` mark on a plotted reading does not meet this rule.

### Where the state is persisted

`metric_mappings.unit_resolution` and `measurements_normalized.unit_resolution` hold one
of five states under a database check.

| State | Meaning | Mapping | Normalized reading |
| --- | --- | --- | --- |
| `absent` | the source gave no unit | yes | yes |
| `absent_default` | the source gave no unit, and fermPlot took the default unit of the metric | yes | yes |
| `resolved` | the text named a unit | yes | yes |
| `explicit_unresolved` | the text named no unit | yes | yes |
| `incompatible` | the unit is on another dimension than the canonical unit | no | yes |

- A check on `metric_mappings` ties the state to the unit
  (`chk_metric_mappings_unit_resolution_unit`). `resolved` and `absent_default` have a
  `unit_id`, and `absent` and `explicit_unresolved` have none.
- A normalized reading that uses a default unit also records
  `norm_metadata.unit_assumption = "metric_default"`, whatever absent state its mapping
  holds.
- `original_unit_id` is the resolved source unit or NULL. It never holds a default unit.

`metric_mappings.unit_symbol_raw` keeps the unit text of the file. Readers trim the
surrounding whitespace and then cut the text to 50 characters (`stated_unit`). The
column is NULL when the text is blank.

The cut can change the unit. Example: `C`, 49 spaces and `K` becomes `C` and spaces,
which trims to `C`. Thus unit text of 50 characters or more is always
`explicit_unresolved` (`UnitResolver.resolve_stated`). The preview, normalization and
unit evidence all read the text through that function.

- Neither a metric default nor the unit of a channel rule replaces such text.
- With no channel rule, ingestion withholds the readings as unresolved.
- Under a metric rule, ingestion refuses the file with `layout_unit_conflict`
  (`source-profiles.md`).
- A unit that a person sets on such a mapping belongs to the mapping. The header keeps
  its text.

An `explicit_unresolved` channel has no `unit_id` on the mapping and on its normalized
readings, and no `original_unit_id`. Its readings keep the original value and are
`suspect`. An `incompatible` reading keeps the source unit in `unit_id` and
`original_unit_id`, and the source value. It is `suspect` and records
`norm_metadata.code = "unit_incompatible"`.

The curate step writes neither state into `measurements` (`UNCURATABLE_UNIT_STATES`).
The normalize step counts both, by column and by reason. The reader sees the counts in
two places:

- `GET /runs/{id}/data` returns one `unit_unresolved` warning. Each detail entry has a
  `reason` of `unresolved` or `incompatible`.
- `GET /ingestions/{job_id}` returns one job warning for each reason.

`GET /data/normalized` returns the `unit_resolution` that the generation stored for each
reading, including a default unit. fermPlot does not compute it again from a mapping that
a person edited later. A channel whose conversion fermPlot refused has no stored reading.
The mapping API reports it.

### Absent units

Normalization can store the canonical unit of the metric for a channel with no unit, and
it records that assumption. A run read shows those readings only when the active pilot
catalog plan says `absent_unit: adopt_canonical` for that metric and canonical unit.
The readings need no reprocess when a plan becomes active
(`backend/tests/test_absent_unit_admission.py`). The channel must also pass the mapping
check and the unit evidence check. The mapping check withholds a mapping that came from
neither an exact match nor a channel rule, unless a person confirmed it.

- For any other metric, the eligibility check withholds such readings as
  `reported_unit_missing` (`services/stored_channel_eligibility.py`).
- A person decides the unit on the metric mapping. fermPlot asks for no confirmation on
  each observation that a metric has no unit.
- The data view of the run lists the withheld readings as an exclusion and offers no
  review of them.

## Assay units and canonical values

The assay writes check the unit of each assay result against the canonical unit of its
metric.

- fermPlot refuses a known unit whose root differs from the root of the canonical unit,
  with `assay_unit_incompatible`. The refusal names the metric, the unit and the
  canonical unit.
- Assay file ingestion makes this check on each parsed row before it writes a sample or
  an assay result. Its refusal also names the row. Thus a file with one such row leaves
  the run unchanged. It handles an unknown analyte or unit later, row by row.
- The manual API returns `422` with the same code for a numeric result.
- A metric with no canonical unit accepts any unit and converts nothing.

`assay_results.canonical_value_numeric` and `canonical_unit_id` hold the value in the
canonical unit. They sit beside the reported `value_numeric` and `unit_id`, which nothing
overwrites. A database check keeps the two canonical fields both set or both empty
(`chk_assay_results_canonical_pair`).

The assay read APIs return both values and `canonical_status`
(`services/assay_reads.py`):

| `canonical_status` | Meaning |
| --- | --- |
| `converted` | the canonical value exists |
| `no_canonical_unit` | the metric has no canonical unit |
| `no_value` | the assay result has no number |
| `unconvertible` | the metric has a canonical unit, and the result has no canonical value |

Only `unconvertible` is a defect, and the overlay excludes only those assay results for
that reason. A write refuses an incompatible unit. So `unconvertible` marks an assay
result from before that check, or one whose metric got its canonical unit later.

A run read applies its reasons in this order (`run_assay_ineligibility_reason`,
`services/scientific_eligibility.py`): no acquisition, no canonical unit
(`canonical_unit_missing`), another unit evidence reason, then `result_censored`. The
check for a canonical unit takes the unit that the result stores before the current
default of the metric. The run page draws each eligible assay result at its canonical
value. Its series descriptor names the canonical unit.

### Censored assay results

An analyzer can report a bound in place of a measured value. Examples: `< 10.04` means
the value is below 10.04, and `> 0.264` means it is above 0.264.
`assay_results.censoring` records this.

- `left` means the true value is below `value_numeric`. `right` means it is above. NULL
  means a measured value.
- The check `chk_assay_results_censoring` allows a `censoring` only on a row with a
  `value_numeric` and no `measurement_id`. A curated reading has no censoring, and its
  channel would read the bound as exact.
- The bound converts to the canonical value as any other value does.
- Some readers write `censoring` (`source-interpretation.md`). Every other assay write
  leaves it NULL.

fermPlot stores a censored assay result and never uses it as a number.

- The assay read APIs return it with its `censoring`.
- Run reads, run exports and input resolution withhold it as `result_censored`
  (`run-data.md`, `scientific-specifications.md`).
- A run read returns it apart from the eligible assay results, when censoring is its only
  reason and the request selects its quality. A plot draws it at its bound with the
  open censored marker.
- Text shows a censored value as its bound behind the sign, `< 10.04` or `> 0.264`, in
  the number format of a measured value.
- The run export's `assays.csv` has a `censoring` column: `left`, `right` or empty.

## Metric mappings

A metric mapping gives one channel of a source its metric and unit. A technician edits
and confirms mappings. Both actions change no stored reading until a reprocess of the
source.

A reprocess keeps each mapping that a person confirmed or that has `resolution_method =
'manual'` (`KEPT_MAPPING`, `services/ingestion_pipeline.py`). It deletes every other
mapping of the source and resolves those channels again. Thus a reprocess never revisits
the unit that a person chose.

- An edit that changes the metric or the unit records `resolution_method = 'manual'`
  (`update_mapping`, `services/metric_mapping_commands.py`). It ignores any method that
  the request names. Neither the web client nor the local MCP adapter sends one.
- An edit that changes neither records the method that its request names. A reprocess
  then resolves it again, unless a person confirmed it or its method is `manual`.
- An edit that names a unit records `resolved` and that unit. An edit that names the
  default unit that fermPlot assumed also records `resolved` and `manual`, although the
  unit ID stays the same.
- An edit can name only an active metric and a unit of the catalog.
- fermPlot refuses to confirm a mapping with no metric (`422 mapping_unresolved`).

A restore of a mapping snapshot keeps the `unit_resolution` of the snapshot. A snapshot
with no state keeps the current state when that state fits the restored unit. Otherwise
the restore records `resolved` for a unit and `absent` for none (`restore_mapping_state`).

A technician can change the metric of a mapping with the edit above, and the change
applies at the next reprocess. A scientist can change it with a curation
(`remap_metric`, `services/curation/remap_handler.py`). The curation sets the mapping
to `manual` and confirmed, then reprocesses the source. It makes no override on a reading. Its audit entry gives
`affected_counts`, as stated in "Mapping review".

## Channel rules

Normalization gives each channel of a source its binding in this order:

1. a kept mapping of the source, confirmed or `manual`;
2. the rule for the exact channel name in the source profile revision that the source
   pins (`data_sources.channel_rules_revision_id`, `source-profiles.md`);
3. the metric resolver.

A rule becomes an ordinary unconfirmed `metric_mappings` row with `resolution_method =
'profile'` (`bind_channel`, `services/channel_rules.py`). The mapping of a metric rule
names the metric and unit of the rule, `resolved`, with confidence 100.

- A `profile` mapping is neither confirmed nor `manual`. A reprocess deletes it, and
  normalization writes it again from the pinned revision.
- A person can confirm a `profile` mapping, or make an edit that changes its metric or
  unit. A reprocess then keeps it as any other. An edit that changes neither leaves it
  `profile`.
- No edit can name `profile`. An edit that moves a mapping off `profile` clears its
  `ignore_reason`.

The mapping of an ignore rule names no metric and no unit, and holds `absent`. It records
the reason of the rule in `ignore_reason`. The check `chk_metric_mappings_ignore_reason`
allows `setpoint`, `controller_output` or `not_wanted`, only on a `profile` row with no
metric and no unit.

- An ignored channel keeps its raw readings and has no normalized or curated reading.
- An ignored channel differs from an unresolved channel. The normalize step lists it under
  `ignored_columns` with its reason, and never under `unresolved_columns`.
- The notice for an empty run counts only unresolved mappings.

The ignore is a mapping row for a reason. Review reads the mapping rows, and a reprocess
writes them again. A channel with no row reads as one that the resolver skipped. Thus
nobody could tell a reviewed "not wanted" from a channel that nobody examined.

## Mapping review

The mapping review rows come from `GET /api/runs/{run_id}/metric-mappings`,
`GET /api/data-sources/{data_source_id}/metric-mappings` and the response of each mapping
write (`api/metric_mapping_views.py`). Each row gives `unit_resolution` and
`unit_symbol_raw`.

The review panel (`mapping-review-panel.tsx`) shows these facts:

- the state of the unit: resolved, absent, a metric default or unresolved;
- the unit text of the file, apart from the resolved unit;
- that an edit or a confirmation changes existing data and plots only after a reprocess.

The panel never presents an absent unit as proof that a metric has no dimension.

`source_profile` names the profile and revision whose rule gives a `profile` mapping its
binding. It names the revision that the source pins, under one condition. The rule of
that revision for the channel gives the metric and unit of the mapping. Or the rule
ignores the channel for the reason of the mapping.

- It is null for a mapping of any other method.
- It is null for a `profile` mapping that the pinned revision binds otherwise. That
  happens after a person applies newer rules and before a reprocess writes them. It also
  happens on a confirmed mapping, which a reprocess keeps.

The panel offers no Confirm on an unconfirmed `profile` mapping. It shows the mapping as
"From <profile>, revision <n>" when the row names a revision. A person approved the
binding with the revision. A confirmed mapping stays, so a confirmation would keep this
binding after a later revision changes the rule. The metric and unit pickers stay.

- On a `profile` mapping, a pick of the unit that the mapping already has offers no
  Confirm either.
- A different metric or unit records `manual`, as any edit does.

`source_data_context` summarizes the channel rows (`measurement_channels`) of the
source and column of the mapping. It reads them as ingestion stored them, before
overrides.

- `raw_count` is the number of stored readings of the column, over all chunks. A cell that
  normalization did not keep is not in the count.
- A column with no channel row reports `raw_count: null`, no range and no samples. Such a
  column is an ignored channel, a column with no metric, or a column whose unit did not
  resolve. Its file cells exist, but fermPlot stores none of them. The panel shows `—`.
- `time_hours_min` and `time_hours_max` are the first and last elapsed hours of the
  column on the current time basis.
- `value_numeric_min`, `value_numeric_max` and the `value_numeric` of each sample are
  finite values as the source reported them.
- Where the source unit differs from the canonical unit, these values are the stored
  source values. Otherwise they are the stored values. A reading with no finite value
  reports `null`.
- `unit_raw_values` and the `unit_raw` of each sample give the symbol of the resolved
  source unit, or none when the source gave no unit. The text of the file is the
  `unit_symbol_raw` of the mapping.
- `sample_values` are the first five readings of the first chunk of the column, in source
  row order. A sample carries no source text, because channel rows hold none.

The audit entry of a metric change gives `affected_counts` for the same readings
(`mapping_counts`, `services/audit_snapshots.py`). `raw_rows` counts each stored reading
of the column. `curated_rows` counts those that the mapping itself normalized. Both are
`0` for a column with no channel row.

## Series identity

Metric identity says which quantity an observation is. Series identity says which
plotted line an observation belongs to.

- One series holds the observations of one acquisition of one run, with one metric, one
  recorded metric version, one unit and one coordinate view. Observations that differ
  in any of these belong to different series.
- A plot can draw several acquisitions of manual assay results with one marker group.
  Each acquisition keeps its own series.
- One metric can give several series on one run. That is the correct result for data in
  several units or frames.
- fermPlot never merges two series implicitly. The same metric code is no merge policy.
  A merge needs a named policy with a version, recorded with the result.
- Each reduction step works inside one series: bucketing, extreme selection and the rest
  of the reduction in `run-data.md`.
- A read never converts or merges observations in different units. Ingestion already
  converted readings to the canonical unit, so those readings share one unit.

`run-data.md` states the `series_id`, the descriptor and the `unit_mismatch` warning.
`run-comparison.md` states how the comparison API handles several units. The comparison
page has two unit modes (`frontend/src/features/comparison/lib/compare-cohort.ts`):

- Warn draws each unit of a metric in its own panel.
- Strict keeps the unit that most series have, and names each series that it leaves out.
- A summary cell shows a value only when the run has exactly one series of the metric.
- No client converts a value.

## Historical canonical adoption

An operator can give metrics a canonical unit and convert the existing assay results in
one transaction (`db/adopt_canonical_units.py`). The operator writes a plan that names
the unit of each metric. A null unit leaves a metric that has no canonical unit as it
is. The adoption refuses a `replaces` entry with a null unit.

- The adoption keeps reported values, sample identities and source links unchanged.
- Each changed run gets a new data revision and an audit entry in its workspace.
- Each catalog change gets a metric revision and a global audit entry.
- A second run of the same plan changes nothing.
- A numeric assay result with no reported unit that converts makes the adoption refuse.
  Thus no assay result leaves the canonical views without notice.
- A plan replaces an existing canonical unit only where its `replaces` names that unit.

The old corpus loader wrote `synthetic_csv` assay results with the `column_name` and
`synthetic: true`, but with no reported unit. For those assay results only, the adoption
reads the unit from the stored header through the header parser and unit resolution. It
audits the counts of the units it found and digests before and after. It never takes a
reported unit from the chosen canonical unit.
