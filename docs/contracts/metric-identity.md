# Metric identity contract

This contract states how fermPlot names a metric, holds its unit and converts values
between units. It also states how a channel of a source gets its metric mapping, and
which observations one plotted series holds.

The catalog of metrics, units and species is platform data. A platform admin changes it through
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
  (`_generate_code`, `api/endpoints/metrics.py`). It joins the nonempty lower-case
  snake-case fragments of the display name and qualifiers. A qualifier contributes
  its field name and value when the value gives a nonempty fragment. For example,
  "Glucose" with method "HPLC" gives `glucose_method_hplc`.
- fermPlot refuses a code longer than 50 characters with `422 metric_code_too_long`, and
  a code that exists with `409`.
- A metric edit leaves `code`, `is_active` and `data_type` unchanged
  (`_PROTECTED_FIELDS`). fermPlot never rewrites an existing code.
- A metric has one row and no version graph. Each observation records the metric and a
  metric version (`measurement_type_version`). Normalization and manual assay writes
  record the metric's current version at write time. A manual assay request cannot
  choose the version. A later metric edit changes neither field on the observation.

Reads select observations by metric code (`stored_channel_statement`,
`services/channel_fetch.py`). That works only because the code is unique in the
deployment. The stored-channel selector ignores `is_active` and `is_reviewed`.
Deactivating a metric does not by itself hide its observations.
The metric list (`GET /api/metrics`) leaves out inactive
metrics unless the request asks for them. It is an offset list, ordered by name and then
code, and its `total` counts the rows the same filters select.
Repeat `quantity_kind` to match any of the supplied kinds. `species` matches one
species catalog code exactly. `response_quantity=harvest_titer` applies the same metric
eligibility rule as [harvest titer authoring](scientific-specifications.md#harvest-titer).
Each list item reports its `analysis_role` or `null`. An unknown kind returns `422`.
A valid species code with no matching metrics gives an empty list.

Offline analyser metrics `total_cell_density` and `dead_cell_density` use `concentration`
for `total_cells` and `dead_cells` in the same unit tree as `viable_cell_density`.
`pco2` and `po2` use `partial_pressure` for `carbon_dioxide` and `oxygen`. The pressure
tree converts 1 mmHg to 0.1333224 kPa. [NIST Guide to the SI, Appendix B.8](https://www.nist.gov/pml/special-publication-811/nist-guide-si-appendix-b-conversion-factors/nist-guide-si-appendix-b8).

## Catalog changes

- A platform admin can set `analysis_role` to `biomass`, `product`, `substrate`, `peak`
  or `null` when creating or editing a metric. Omitting it on an edit keeps the current role.
- fermPlot refuses a change to the `product` role with `409 metric_role_in_use` if any
  non-retired harvest titer response names the metric in its latest specification. The
  refusal detail includes `response_count` across all workspaces and identifies no responses.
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
  `app` import. A canonical-unit backfill records the prior definition and advances
  the metric version. The sentence-case name backfill preserves the version and
  writes no metric history.
- On an empty database that revision finds no row. The seed then inserts the values of
  `db/seeds/metrics.py`.
- The seed gives no metric a `default_unit_id`.

## Physical validation bounds

`valid_range_min` and `valid_range_max` describe what physics permits for the measured
quantity. A physical range flag can mark a reading `suspect`. A supported range uses a
`threshold` rule with severity `warn`, which leaves reading quality unchanged.

| Metric | Physical bounds | Seeded advisory thresholds |
| --- | --- | --- |
| pH | Open at both ends | 0 to 14 |
| Temperature | Absolute zero (−273.15 °C), open above | −5 °C to 150 °C |
| Dissolved oxygen | Open at both ends | 0% to 477% air saturation |

pH and dissolved oxygen probes report calibrated signals. Both metrics have supported ranges and
no physical bounds.
The dissolved oxygen thresholds warn below calibrated zero and above saturation in pure
oxygen at the calibration pressure.
See [Quality and validation flags](measurement-rw.md#quality-and-validation-flags).

## Unknown columns in workspace files

Ingestion of a workspace file uses the existing metric catalog.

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

A metric states what kind of quantity it reports. A species-specific kind also names
the species it describes. Both are nullable columns of `measurement_types`. A
platform admin edits them as any other metric field, with a revision and a new version.

These kinds require a species:

- `concentration`: amount per volume of broth.
- `cell_content`: product mass per dry cell mass (`product_cell_content`, g/g).
- `mass_fraction`: product mass per broth mass (`product_mass_fraction`, wt%).
- `active_titer`: activity per volume (`product_active_titer`, U/mL).
- `amount_in_vessel`: amount in the vessel at that time.
- `cumulative_amount_delivered`: amount fed since the start of the record.
- `cumulative_amount_removed`: amount withdrawn since the start of the record.
- `cumulative_net_gas_exchange`: net amount taken up or released since the start of the record.
- `inlet_gas_fraction` and `outlet_gas_fraction`: fraction of the inlet or outlet gas.
- `volumetric_consumption_rate` and `volumetric_evolution_rate`: rate per volume of broth.
- `vessel_consumption_rate` and `vessel_evolution_rate`: molar rate for the whole vessel.
- `optical_density`: optical density of the culture as a proxy for the named species.

The [titer specification](scientific-specifications.md#titer) defines how a
response combines these quantities with dry cell weight or broth density. Each
activity unit tree is separate from mass concentration. U/mL converts to U/L.

These kinds carry no species:

- `volume`: working volume of broth.
- `cumulative_volume_withdrawn`: broth removed by sampling since the start of the record.
- `vessel_mass` and `bottle_mass`: mass measured at the vessel or at a supply bottle.
- `density`: density of the broth.
- `cumulative_mass_delivered` and `cumulative_volume_delivered`: mass or volume of a
  solution fed since the start of the record.
- `inlet_gas_flow`, `inlet_gas_flow_setpoint`, `outlet_gas_flow` and `analyser_sample_flow`:
  inlet flow, inlet setpoint, outlet flow and the flow the analyzer draws.

`species` names a row of the [species catalog](#species-catalog), such as `glucose`,
`ethanol` or `biomass`. Its lower-case code matches `^[a-z][a-z0-9_]*$` and has at most
50 characters. A metric with a species can name a different catalog row in `reported_as`.
For example, a metric for ammonia reported as nitrogen uses `ammonia` and `nitrogen`.

Both fields reference `species.code` with restricted deletion. An unknown code gets
`422 metric_species_unknown` with the `field` and `species` in its detail. A reporting
basis without a different species gets `422 metric_reported_as_not_allowed`.

- Database checks enforce the kind and species pairing. An unclassified metric has
  neither a kind nor a species.
- The metrics API refuses a write that breaks the pair with `422 metric_species_required`
  or `422 metric_species_not_allowed`. The detail carries `field: "species"` and the
  `quantity_kind` of the check.
- fermPlot checks an edit against the stored fields. When changing a concentration
  to a volume, clear the species and any reporting basis in the same request.
- A kind outside the list, or a species in the wrong form, gets the FastAPI validation
  error of that field.

A reader that needs a classification skips unclassified metrics. The seed classifies
`od_600` as `optical_density` for `biomass` and classifies both `base_weight` and
`feed_delivered` as `cumulative_mass_delivered`. A supply bottle that gets lighter
belongs to a `bottle_mass` metric.
The delivered-counter reader refuses a falling series with `decreasing_counter`.

Measured flows and their setpoints have distinct kinds. Intake and reprocessing check
for standalone `SP` or `setpoint` in the channel label and, for long tables, the value
column header. They withhold a measured flow binding for that channel. Mapping PATCH
refuses the binding with `422 mapping_setpoint_requires_setpoint_metric`, including
an edit that clears the unit. Curation remap refuses it with
`422 setpoint_needs_setpoint_metric`. A source profile can assign a setpoint metric
or ignore the channel. A bare `Flow` waits for a metric choice.

A gas-flow metric uses `mol/h` as its canonical unit. The metrics API checks the
resulting kind and unit together and returns `422 metric_gas_flow_unit_not_molar` with
`field: "default_unit_id"` for an invalid choice. Canonical-unit adoption requires the
same unit and asks the operator to name any previous default in `replaces`.
Scientific reads require a [current gas-flow check](scientific-unit-evidence.md#gas-flow-2026-11-27).

The molar respiratory quotient metric `rq` has canonical unit `mol/mol`. The
[off-gas read](run-data.md#off-gas-rates) identifies controller values as reported
and can flag agreement with a mass basis.

Two metrics can share a species and a kind, such as glucose by HPLC and by enzymatic
assay. The catalog does not rank them. Dry cell weight, viable cell density and optical
density can qualify for the [growth suggestion](run-data.md#growth-rate-window). When
several qualify and the caller omits `metric_id`, the route returns
`metric_choice_required` with all candidates.

The metric history records the classification and reporting basis. Changes to
either advance the catalog epoch and change `scientific_catalog_fingerprint` and
the `catalogue_digest` of a pilot catalog plan. Scientific reads check the current gas-flow
role separately from the metric's unit evidence fingerprint. Assays converted through a
species have their own fingerprint, which changes with the species, reporting basis, or
formula used for conversion. The scientific catalog fingerprint includes species rows,
and the pilot plan's catalog digest also includes species parts.

`product` is the product mass in the vessel, concentration times volume. It falls when a
person samples broth. "Product (kg)" and "Product mass in vessel" resolve to `product`.
"Cumulative Product" and "Cumulative Product Mass" do not automatically bind to
`product`, including when the header supplies a unit. Review the retained source
before assigning a metric to a cumulative header.

## Species catalog

A species row can describe a compound, an ion, an element or a material with no single
formula. Any signed-in principal can read `GET /api/species`. A platform admin creates
a row with `POST /api/species` and edits it with `PATCH /api/species/{species_code}`.
Its code never changes. The API offers no delete.

- `GET /api/species?name=` finds a row by its code, name or alternative name. Lookup trims
  the search term and ignores case. For example, `Dextrose` finds `glucose`.
- The catalog refuses a code or name that belongs to another row. A name clash returns
  `409 species_name_taken` with the name.
- `inchikey` and `pubchem_cid` identify a structure record. Each belongs to at most one
  row (`409 species_inchikey_taken`, `409 species_pubchem_cid_taken`).
- `used_by_cells` records whether cells use up the ingredient. It accepts `yes`, `no`
  or `not_known`, which is the default.

A row can have no formula. A write sets or changes `formula` and `formula_kind` together.
A molecular formula counts atoms in one molecule. A dot can join the water of a hydrate.
An empirical formula gives atom counts per carbon atom and must contain exactly one
carbon atom, as in `CH1.8O0.5N0.2`.
An invalid formula returns `422 species_formula_invalid` with its formula, token,
position and reason.

- A row with no formula has charge zero (`422 species_charge_without_formula`).
- `ash_fraction` is the share of dry mass that the formula does not describe. It is
  at least zero and below one. Only an empirical formula can have it
  (`422 species_ash_fraction_not_allowed`). For r grams of ash per gram of ash-free
  mass, store r / (1 + r).
- A material with no formula can give either or both of `carbon_fraction` and
  `nitrogen_fraction`, in grams per gram. Each is between zero and one, and their sum
  is at most one (`422 species_fractions_above_one`).
- A formula and fractions cannot coexist (`422 species_formula_with_fractions`).
  `fraction_source` must be present exactly when a fraction is present
  (`422 species_fraction_source_mismatch`).

### Parts and derived values

`gives` states how many moles of each part one mole of the whole gives. Glucose
monohydrate gives one glucose and one water. A write that sends `gives` replaces
the whole list.

- The whole and each part need a formula (`422 species_parts_without_formula`,
  `422 species_part_without_formula`). A part must name another catalog row
  (`422 species_part_unknown`, `422 species_part_is_itself`).
- No part can carry more of any element other than hydrogen and oxygen than the whole
  contains (`422 species_part_exceeds_ingredient`).
- A nonempty parts list must account for every element and the total charge.
  Each part's contribution is its atom count or charge times its moles. fermPlot
  compares the sums to the whole with relative and absolute tolerances of 1e-9.
  `422 species_parts_unbalanced` names the whole and the first differing element,
  or `charge`.
- An edit to a part's formula or charge checks each species that gives the part.
  An imbalance reports the species that failed. Removing the formula or making it
  exceed the whole returns `409 species_formula_in_use` and names the dependent.

The API computes `molar_mass`, `degree_of_reduction` and each part's `grams_per_gram`
on read. Molar mass comes from the species formula and is null without a formula.
For an empirical formula, the mass is in grams per carbon mole and includes ash.
The degree of reduction is null when the formula contains an element with no known
valence in the composition module.

### Catalog changes and seed

The platform command serializes species writes with other species writes and with the
seed. An edit records the previous row and its parts in `species_revisions` and
advances its version. Each API create or edit adds one audit entry with target
`species`. A no-op edit leaves the version and audit trail alone.
Writes to species or parts advance the scientific catalog epoch, including seed and
SQL writes.

The backend seeds the catalog from `backend/app/db/seeds/species.csv` on startup. The
seed inserts missing species before their parts and before metrics. It preserves edits
to existing rows. A seed conflict lists each refused code and its reason. The command
inserts no species or metrics and the backend stops startup.
A new code reaches a deployed database at startup. An existing code changes through
a platform admin edit. `record_molar_mass` in the seed file records a reference mass
and the database stores no copy.

The seed supplies a row for each species a seeded metric names. `glucose` names
D-glucose and `acetate` names the ion with charge −1. `total_nitrogen` uses the
element `nitrogen` (N). The gas N2 is `dinitrogen`. `amino_acids`, `product` and
`viable_cells` have no formula. The `biomass` row gives an empirical default,
`CH1.8O0.5N0.2`, with an ash fraction of 0.05/1.05.

Published biomass compositions are species seed rows. The species read includes their
citation, organism, strain, conditions, supported elements, and oxygen and ash basis
from `biomass_compositions.csv`. These references require an explicit species choice.
A run's organism never selects one. A closure uses one only when its biomass metric
names that species (#133 decision 2).

## Units and conversion

A unit is a root, or it names a `base_unit_id` and the ratio that converts a value to
that base unit. The value in the base unit is the value times the factor, plus the
offset. The offset lets a unit such as °F convert to °C.

- The backend converts observations during writes through `services/unit_conversion.py`.
  Run and comparison charts use the numeric values the server returns.
- The historical assay backfill reconstructs canonical values with its own converter.
- The shipped unit catalog has no conversion between mmHg and % of dissolved oxygen.

### Exact conversion ratios

fermPlot holds each factor and offset as an exact integer ratio in lowest terms.
The database requires both parts of a ratio together and a positive denominator.

- The factor is positive. A negative factor reverses each order: a censored `< 10.04`
  becomes a bound on the wrong side, and a minimum becomes a maximum.
- A zero factor maps each value to the offset. The database refuses a factor numerator
  that is zero or negative. The converter refuses a zero or missing factor on a
  derived unit.
- The units API refuses such a factor with `422 {"code":
  "conversion_factor_not_positive", "field": "conversion_factor"}` and writes nothing.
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
JSON number (`parse_ratio`, `core/exact_ratio.py`). A JSON integer stays exact.
For a floating-point number, fermPlot uses the shortest decimal that gives the same
binary64 value. Thus `0.1` is 1/10. fermPlot refuses with `422` a ratio whose reduced
parts do not fit in `bigint`.

The upgrade from decimal ratios preserves each finite decimal exactly. It refuses
a NaN factor or offset and names the unit. The positive-factor upgrade likewise
refuses and names any unit with a nonpositive factor.

### Dimensional compatibility

Two units are compatible when their base-unit chains reach the same root
(`units_share_dimension`). A conversion refuses an incompatible pair. When an admin
assigns a base unit, the units API requires both units to share a `unit_type`. It
refuses a link to the unit itself or to a descendant. The errors are
`422 unit_type_mismatch`, `422 unit_base_is_self` and `422 unit_base_cycle`.

### Canonical unit

The canonical unit of a metric is its `default_unit_id`. Its dimension is the root of
that unit. Ingestion and the assay writes read it through `UnitResolver.canonical_unit`.

- Ingestion attempts conversion when a numeric time-series reading has a resolved
  source unit that differs from the canonical unit and shares its root. If the result
  overflows binary64, ingestion refuses the file with `non_finite_value` and identifies
  the offending reading.
- A metric with no canonical unit keeps the resolved source unit and value, with no
  conversion.
- Ingestion reads the scientific catalog epoch before resolving definitions and after
  building the normalized batch. A change between those reads fails the attempt with
  `scientific_catalogue_changed` before ingestion inserts normalized readings.
  Later edits can stale the saved fingerprint under the
  [unit evidence rules](scientific-unit-evidence.md#assay-and-concurrent-catalogue-amendment-2026-09-05).
- A converted reading keeps the number that the source reported and its resolved source
  unit beside the converted value and unit (`original_value`, `original_unit_id`; on a
  channel row, `source_value` and `source_unit_id`).
- A converted reading records `norm_metadata.conversion_rule`: the ratios of both
  chains as text, such as `"°F[5/9,-160/9]>°C|°C"`. The text identifies the ratios
  that produced the value.
- A stored time-series reading keeps its unit until a reprocess of its source.
  An edit anywhere in the canonical unit's tree can stale that reading's evidence.

## Rate units

`scientific_rate_units` says which unit a rate per native hour has. Example: a row can
say that g/L/h is the change of g/L in one hour.

- Each row has an `output_unit_id`, the key, and a nullable `numerator_unit_id`. Both
  refer to `units` with `RESTRICT`. The database rejects a numerator equal to the output.
- A row means the numerator difference per one native hour. A null numerator means
  inverse hours. A unit with no row has no known rate.
- Catalog validation and guarded rate and unit writes require a root output with
  factor one and offset zero. They reject a numerator that has a rate row of its own
  (`validate_rate_units`, `services/scientific_rate_units.py`). Guarded writes serialize
  with each other. Direct SQL can store a derived output or a numerator with its own rate row.
- fermPlot never reads a rate from a unit symbol or from `unit_type`.
- The table holds no conversion. Products, powers, a rate of a rate and other unit algebra
  are outside its scope.
- A write to the table advances the catalog epoch through the same trigger as `units`.

## Unit resolution

A file gives the unit of a channel as text, such as "g/L" in the header "Glucose (g/L)".
Unit resolution turns that text into a unit of the catalog, or says why it cannot.

### The resolution service and its alias table

`services/unit_resolution.py` resolves unit text for time-series and assay ingestion.
It returns the state, the unit and the reported text. Mapping edits, curation remaps
and manual assay writes use it when they name a symbol. A request that names a unit
UUID looks up the catalog row by ID. Binding by ID also checks the unit's eligibility.

The service matches symbols and aliases already in the catalog (`units.symbol` and
`unit_aliases`). Each alias identifies one unit. A catalog symbol wins over an alias.
The platform unit API edits conversion metadata.
The [gas reference rules](scientific-unit-evidence.md#gas-flow-2026-11-27) restrict the
`mol/h` tree to exact catalog symbols for binding.

- The service trims the surrounding whitespace of the text.
- It turns the micro sign U+00B5 into the Greek small letter mu U+03BC, so `µg/L` and
  `μg/L` are one symbol.
- It never folds case. `mS` and `ms`, `Pa` and `pA`, `RPM` and `rpm` are different symbols.

Bundled workbook profiles resolve `rpm`, `Celsius`, and `%DO` through aliases to `RPM`,
`C`, and `%` respectively. The workbook alias revision reuses matching aliases and refuses
conflicting aliases or symbols. Its downgrade removes only the aliases it inserted.

A column header gives its unit in parentheses or in square brackets: `pH [pH]` and
`OD600 [AU]` give `pH` and `AU`. The first such text is the unit text of the column. The
metric resolver drops a bracketed or parenthetical unit suffix. The CSV review slug
also strips unit text. Metric creation uses the full display name to generate its code.

The unit text is one of three outcomes:

- `absent`: the source gave no unit text.
- `resolved`: the text matched a catalog symbol or an alias.
- `explicit_unresolved`: the source gave unit text, and nothing matched it.

When the metric resolver binds the channel, normalization keeps the source text of an
`explicit_unresolved` reading and leaves its unit unset. Curation excludes the reading
from plots and calculations. See [Channel rules](#channel-rules) for files bound by a
profile metric rule.

### Where the state is persisted

`metric_mappings.unit_resolution` and `measurements_normalized.unit_resolution` hold one
of five states under a database check.

| State | Meaning | Mapping | Normalized reading |
| --- | --- | --- | --- |
| `absent` | no unit selected, including ignored channels and mappings whose unit an operator cleared | yes | yes |
| `absent_default` | the source gave no unit, and fermPlot took the default unit of the metric | yes | yes |
| `resolved` | source text, a channel rule or an operator selected a catalog unit | yes | yes |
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

`GET /data/normalized` reads `unit_resolution` from the stored curated channel.
A later mapping edit leaves that state in place until reprocess. New unresolved and
incompatible readings stay in normalization records and produce no points for the
endpoint. Their mappings appear in the mapping API.

For historical rows, the unit-state backfill keeps confirmed mappings' chosen units
as `resolved`. Other mappings get a state based on their original header and the
catalog. The backfill copies the state to normalized rows without replacing their
values or units. A historical unresolved row can retain an earlier curated reading
until reprocess.

### Absent units

Normalization can store the canonical unit of the metric for a channel with no unit, and
it records that assumption. A run read shows those readings only when the active pilot
catalog plan says `absent_unit: adopt_canonical` for that metric and canonical unit.
The readings need no reprocess when a plan becomes active
(`backend/tests/test_absent_unit_admission.py`). The channel must also pass the mapping
check and the unit evidence check. The mapping check withholds a mapping that came from
neither an exact match nor a channel rule, unless a person confirmed it. A historical
unit review can admit or withhold individual row ranges. See
[unit evidence](scientific-unit-evidence.md) for the decisions and evidence that apply.

- For any other metric, the eligibility check withholds such readings as
  `reported_unit_missing` (`services/stored_channel_eligibility.py`).
- A person decides the unit on the metric mapping. fermPlot asks for no confirmation on
  each observation that a metric has no unit.
- The data view of the run lists the withheld readings as an exclusion and offers no
  review of them.

## Assay units and canonical values

Assay file ingestion and numeric manual assay writes accept units that share the
canonical unit's root or convert through the metric's species. The refusal
`assay_unit_incompatible` names the metric, reported unit, and canonical unit.

- File ingestion checks all parsed rows before it writes a sample or result. The
  refusal names the row and leaves the run unchanged. Preflight uses the same refusal
  when the catalog rejects a reported or canonical unit. The writer handles unknown
  analytes or units later, row by row.
- The manual API returns `422` for an incompatible numeric result. A manual text
  or JSON result can record an incompatible unit without a canonical value. If the
  catalog rejects the canonical unit, the manual API returns `422 unknown_unit` with
  the canonical symbol and an empty `accepted_units` list.
- A metric with no canonical unit accepts any catalog unit and converts nothing.

`assay_results.canonical_value_numeric` and `canonical_unit_id` hold the value in the
canonical unit. They sit beside the reported `value_numeric` and `unit_id`.
Historical adoption can recover a missing reported unit from the retained header.
A database check keeps the two canonical fields both set or both empty
(`chk_assay_results_canonical_pair`).

The assay read APIs return both values and `canonical_status`
(`services/assay_reads.py`):

| `canonical_status` | Meaning |
| --- | --- |
| `converted` | the canonical value exists |
| `canonical_unit_missing` | the result has a number but no canonical value, and the metric has no current canonical unit |
| `no_value` | the assay result has no number |
| `unconvertible` | the result has a number but no canonical value, and the metric has a current canonical unit |

An older result can be `unconvertible` if its unit failed to convert or its metric
gained a canonical unit after the write. The overlay requires a finite canonical value
and reports `unconvertible` separately.

A run read checks the acquisition first, then unit eligibility, then censoring
(`run_assay_ineligibility_reason`, `services/scientific_eligibility.py`).
It reports `canonical_unit_missing` in place of `unit_evidence_unreviewed` when
neither the result nor the metric has a canonical unit. Other unit reasons stand.
The run page draws eligible assay results at their canonical value. The series
descriptor gives the canonical unit for the axis.

### Assays in moles and grams

Numeric assays convert between the `mM` and `g/L` unit trees through the molar mass
of the metric's species. One `mM` is 1/1000 mol/L. Each unit tree applies on its side,
so a value in `mg/L` can also convert to `mM`. The conversion uses the binary64 molar
mass as a rational value and rounds the final value to binary64.

- Conversion uses the metric's `reported_as` if supplied, or its `species`. A reporting
  basis requires one mole of the metric species per mole of the reporting species,
  counting elements other than hydrogen and oxygen.
- For the paired roots, `assay_unit_incompatible` names the reason and species if the
  conversion basis is missing. The reason is `metric_species_missing` when the metric
  names no species, `species_formula_missing` when either required formula is missing,
  or `reported_as_not_convertible` when the reporting basis is incompatible.
- A profiled `NH4+` header mapped to `ammonia_conc` refuses mass units with reason
  `ammonium_mass_basis` unless the metric reports ammonium. The check runs even when
  the metric has no canonical unit.
- The manual API lists paired-root symbols for an unknown unit when the metric has a
  valid conversion basis. Text results take no species.

[Unit evidence for converted assays](scientific-unit-evidence.md#assays-converted-through-a-species-2026-11-27)
records the species and molar mass.

### Censored assay results

An analyzer can report a bound in place of a measured value. Examples: `< 10.04` means
the value is below 10.04, and `> 0.264` means it is above 0.264.
`assay_results.censoring` records this.

- `left` means the true value is below `value_numeric`. `right` means it is above.
  NULL means the row carries no censoring. It can hold a number or a nonnumeric result.
- The check `chk_assay_results_censoring` allows a `censoring` only on a row with a
  `value_numeric` and no `measurement_id`. A curated reading has no censoring, and its
  channel would read the bound as exact.
- The bound converts to the canonical value as any other value does.
- Some readers write `censoring` (`source-interpretation.md`). Every other assay write
  leaves it NULL.

fermPlot stores the bound and withholds it from numeric analysis.

- The assay read APIs return the bound with its `censoring`. The Assays tab can sort
  results by that bound.
- Run reads and exports report `result_censored` after acquisition and unit checks pass.
  Input resolution also withholds the bound after its other eligibility checks
  (`run-data.md`, `scientific-specifications.md`).
- A run read returns it apart from the eligible assay results, when censoring is its only
  reason and the request selects its quality. A plot draws it at its bound with the
  open censored marker.
- Text shows a censored value as its bound behind the sign, `< 10.04` or `> 0.264`, in
  the number format of a measured value.
- In the run export, `assays.csv` places `censoring` after the reported value.
  It holds `left`, `right` or an empty cell. The export retains the bound in the
  reported value even when it withholds the canonical value.

## Metric mappings

A metric mapping gives one channel of a source its metric and unit. A technician edits
and confirms mappings. Both actions change no stored reading until a reprocess of the
source.

The list filter accepts `exact`, `fuzzy`, `manual`, `profile` and `unresolved`.

A reprocess keeps mappings that a person confirmed, mappings with `resolution_method =
'manual'`, and mappings with an operator-selected unit (`KEPT_MAPPING`,
`services/ingestion_pipeline.py`). It deletes every other mapping of the source and
resolves those channels again.

- An edit that changes the metric or the unit records `resolution_method = 'manual'`
  (`update_mapping`, `services/metric_mapping_commands.py`).
- An edit that names a unit records `resolved` and that unit's operator origin. When
  the metric and unit IDs stay the same, the edit keeps the metric's resolution method.
- `PATCH /api/metric-mappings/{id}` accepts `measurement_type_code`, `unit_id`,
  `unit_symbol`, `clear_unit`, and `confirm`. Unknown fields return `422`.
- An edit can name only an active metric and a unit of the catalog.
- fermPlot refuses to confirm a mapping with no metric (`422 mapping_unresolved`).

A mapping stores its unit origin alongside its unit ID. Curation records the origin in
its audit snapshot and restores it on reversal.

A restore of a mapping snapshot keeps the `unit_resolution` of the snapshot. A snapshot
with no state keeps the current state when that state fits the restored unit. Otherwise
the restore records `resolved` for a unit and `absent` for none (`restore_mapping_state`).
For snapshots without an origin, a pre-remap mapping or curation audit can establish
an operator's unit choice. When an audit predates unit state, fermPlot uses the
recorded request and the before and after unit IDs. If an earlier reversal lacks an
origin, recovery follows its audit link to the reversed remap and looks for the choice
that remap replaced. Matching generation evidence or a header that still resolves to
the saved unit can establish a header origin. A saved default or profile declaration
keeps its origin. fermPlot clears any ambiguous unit and returns it to unit review.

A technician can change the metric of a mapping with the edit above, and the change
applies at the next reprocess. A scientist can change it with a curation
(`remap_metric`, `services/curation/remap_handler.py`). The curation sets the mapping
to `manual` and confirmed, then reprocesses the source. It makes no override on a reading. Its audit entry gives
`affected_counts`, as stated in "Mapping review".

## Channel rules

Normalization gives each channel of a source its binding in this order:

1. a kept mapping of the source ("Metric mappings");
2. the rule for the exact channel name in the source profile revision that the source
   pins (`data_sources.channel_rules_revision_id`, `source-profiles.md`);
3. the metric resolver.

When normalization uses a profile metric rule that names a unit, the file's unit text
must agree with the rule. An unknown unit, text that reaches the 50-character lookup
limit, or a unit that resolves to another catalog entry causes `layout_unit_conflict`.
The gas reference rules let a declared reference qualify an ambiguous gas spelling
with a matching volume scale, time base, and any stated conditions. A kept mapping
bypasses the profile comparison. A metric-only rule uses the normal unit binding check
with the file's stated unit. See [Source profiles](source-profiles.md#channel-rules) for
preview and approval.

A rule becomes an ordinary unconfirmed `metric_mappings` row with `resolution_method =
'profile'` (`bind_channel`, `services/channel_rules.py`). A metric rule names the metric
with confidence 100. The mapping stores the bound unit, resolution state, and unit origin.

- A reprocess derives `profile` mappings again from the pinned revision unless
  a person confirmed the mapping or declared its unit. The API can confirm a
  `profile` mapping that names a metric.
- A metric or unit change records `manual`. An edit that leaves both alone keeps
  `profile` unless it supplies another resolution method.
- Normalization creates fresh `profile` mappings. A snapshot restore can bring back
  that method. A mapping edit cannot request `profile`, and moving off it clears
  `ignore_reason`.

The mapping of an ignore rule names no metric and no unit, and holds `absent`. It records
the reason of the rule in `ignore_reason`. The check `chk_metric_mappings_ignore_reason`
allows `setpoint`, `controller_output` or `not_wanted`, only on a `profile` row with no
metric and no unit.

- An ignored channel keeps its raw readings and has no normalized or curated reading.
- An ignored channel differs from an unresolved channel. The normalize step lists it under
  `ignored_columns` with its reason, and never under `unresolved_columns`.
- The notice for an empty run counts only unresolved mappings.

## Mapping review

The mapping review rows come from `GET /api/runs/{run_id}/metric-mappings`,
`GET /api/data-sources/{data_source_id}/metric-mappings` and the response of each mapping
write (`api/metric_mapping_views.py`). Each row gives `unit_resolution` and
`unit_symbol_raw`. A channel with no mapping has no review row. An ignore rule
creates a mapping, so its channel has a row with its reason.

The review panel (`mapping-review-panel.tsx`) shows these facts:

- the state of the unit: resolved, absent, a metric default or unresolved;
- the unit text of the file, apart from the resolved unit;
- that an edit or a confirmation changes existing data and plots only after a reprocess.

The panel never presents an absent unit as proof that a metric has no dimension.

The mapping stores the unit's origin alongside its unit ID. Selecting a unit records an
operator choice, even when it names the same unit as the header or metric default. A
curation remap records the origin in its audit snapshot and restores it on reversal.
For older snapshots, a pre-remap mapping or curation audit can establish an operator's
unit choice. If an earlier reversal lacks an origin, recovery follows its audit link to
the reversed remap and looks for the choice that remap replaced. Matching generation
evidence or a header that still resolves to the saved unit can establish a header
origin. A saved default or profile declaration keeps its origin. Recovery clears any
remaining ambiguous unit and returns it to unit review.

`source_profile` names the profile and revision whose rule gives a `profile` mapping its
binding. The pinned revision's rule must reproduce the mapping's metric, unit,
resolution state, and unit origin. An ignore rule must reproduce the stored reason.

- It is null for a mapping of any other method.
- It is null for a `profile` mapping that the pinned revision binds otherwise. That
  happens after a person applies newer rules and before a reprocess writes them. It also
  happens on a confirmed mapping, which a reprocess keeps.

Normalization evidence for a retained profile mapping carries the original binding
revision and uses the mapping's persisted unit origin.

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
- A column with no curated channel row reports `raw_count: null`, no range and no
  samples. This includes ignored or unbound columns and those with unresolved or
  incompatible units. The file cells can still exist in raw ingestion storage.
  The panel shows `—`.
- `time_hours_min` and `time_hours_max` are the first and last elapsed hours of the
  column on the current time basis.
- `value_numeric_min`, `value_numeric_max` and the `value_numeric` of each sample are
  finite values as the source reported them.
- Where the source unit differs from the canonical unit, these values are the stored
  source values. Otherwise they are the stored values. A reading with no finite value
  reports `null`. When the units differ and a chunk has no stored source values, the
  chunk contributes no bounds and its sample values are null.
- Each sample's `unit_raw` gives the symbol of the stored channel's source unit, or
  null if the channel has no source unit. `unit_raw_values` lists the distinct source
  unit symbols across chunks. A profile rule can supply that unit when the file gives
  none. The mapping's `unit_symbol_raw` keeps the file's unit text and is null for blank text.
- `sample_values` are the first five readings of the column's first chunk, or all of
  that chunk if it has fewer. They appear in source row order. A sample carries no
  source text.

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
- One metric can give several series on one run, including a separate series for
  observations with no unit. Run data and comparison keep each discovered series
  identity even when the metric codes match.
- Each reduction step works inside one series: bucketing, extreme selection and the rest
  of the reduction in `run-data.md`.
- Run data and comparison return observations in their stored units. Ingestion
  keeps a source value and unit when the metric has no canonical unit.

[Run data](run-data.md) states the `series_id`, the descriptor and the `unit_mismatch`
warning. The [run chart rules](run-data.md#run-charts) describe how Overlay and Panels
display series with different units. [Run comparison](run-comparison.md) states how
the comparison API handles several units. The comparison page has two unit modes
(`frontend/src/features/comparison/lib/compare-cohort.ts`):

- Warn draws different units in separate panels. Series of one unit can also split
  across panels by method, basis, metric version, acquisition kind or coordinate view.
- Strict keeps the most common displayed unit, with ties in cohort order. It lists
  exclusions by run name and unit.
- A summary cell can show a value when the run has exactly one series of the metric
  and that series is visible and unreduced.

## Historical canonical adoption

An operator can give metrics a canonical unit and convert the existing assay results in
one transaction (`db/adopt_canonical_units.py`). The operator writes a plan that names
the unit of each metric. A null unit leaves a metric that has no canonical unit as it
is. The adoption refuses a `replaces` entry with a null unit. Applying the plan
requires all running ingestion attempts to finish first.

- The adoption keeps reported numbers, sample identities and source links unchanged.
- Each changed run gets a new data revision and an audit entry in its workspace.
- Each catalog change gets a metric revision and a global audit entry.
- A second run of the same plan changes nothing.
- A numeric assay result with no reported unit that converts makes the adoption refuse.
- A numeric result can have its reported unit on the root paired with the target's root,
  as `mM` is with `g/L`. The adoption converts it through the molar mass of the metric's
  species, as ingestion does. The adoption writes its unit evidence again with the
  species, the molar mass and the metric's species fingerprint. A metric with no species, or a species with no
  formula, makes the adoption refuse, and the message names the reason and the species.
  A reported unit on any other root also refuses.
- A plan replaces an existing canonical unit only where its `replaces` names that unit.

The adoption can recover an absent reported unit for a finite numeric, source-owned
`synthetic_csv` result with `synthetic: true` metadata. It resolves the explicit unit
in the stored `column_name` header and records that unit beside the reported number.
The audit includes the counts of recovered units and the before and after digests.
