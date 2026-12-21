# Metric, unit, species, and organism identity

Platform catalog rules for metrics, units, chemical species, organisms, exact-ratio conversions, unit evidence, censoring, and plotted series identity. All catalog tables are global platform data mutated through `run_global_command`.

## Metrics and organisms

### Metric identity

Each catalog metric (`measurement_types`) has a deployment-unique immutable `code` (snake_case, `≤ 50` characters, generated from display name plus nonempty `method`, `basis`, `wavelength`, and `assay_type` qualifiers). Editing a metric records its prior definition (including sub-metric links) in `metric_revisions` and increments `current_version`. Observations pin `(measurement_type_id, measurement_type_version)` at write time; later edits or deactivation (`is_active = false`) do not hide or alter stored observations.

- **Analysis roles:** optional `biomass`, `product`, `substrate`, or `peak`. While any active harvest titer response references a metric, removing its `product` role or changing or clearing its `quantity_kind` returns `409 metric_role_in_use`.
- **Physical vs. advisory bounds:** `valid_range_min` and `valid_range_max` mark physically impossible values `suspect`. Advisory ranges (`threshold` rules with severity `warn`, such as pH `0–14`, temperature `−5–150 °C`, DO `0–477%` air saturation) leave reading quality unchanged.
- **Unknown file columns:** columns lacking a kept mapping or source-profile rule resolve by exact match on active metric code, name, or alias (after stripping bracketed/parenthetical unit suffixes), or by a unique fuzzy match (`≥ 90` similarity, never auto-binding cumulative quantity kinds or ambiguous names). Unresolved columns retain raw readings only.

### Quantity kinds and species pairing

Database checks enforce strict pairing between `quantity_kind` and `species`:

- **Species required:** `concentration`, `cell_content`, `mass_fraction`, `active_titer`, `amount_in_vessel`, `cumulative_amount_delivered`, `cumulative_amount_removed`, `cumulative_net_gas_exchange`, `inlet_gas_fraction`, `outlet_gas_fraction`, `volumetric_consumption_rate`, `volumetric_evolution_rate`, `vessel_consumption_rate`, `vessel_evolution_rate`, `optical_density`. Optional `reported_as` names a distinct catalog species (for example, `ammonia` reported as `nitrogen`).
- **Species forbidden:** `volume`, `cumulative_volume_withdrawn`, `vessel_mass`, `bottle_mass`, `density`, `cumulative_mass_delivered`, `cumulative_volume_delivered`, `inlet_gas_flow`, `inlet_gas_flow_setpoint`, `outlet_gas_flow`, `analyser_sample_flow`.

Headers containing standalone `SP` or `setpoint` are barred from binding measured flow metrics (`mapping_setpoint_requires_setpoint_metric` / `setpoint_needs_setpoint_metric`). Gas-flow metrics require canonical unit `mol/h`.

### Species catalog

Species rows describe chemical compounds, ions, elements, or complex materials (`used_by_cells`: `yes`, `no`, or `not_known`). Codes are immutable (`^[a-z][a-z0-9_]*$`, `≤ 50` chars); `inchikey` and `pubchem_cid` are unique when set.

- **Composition:** a molecular formula (with optional hydrate separator), an empirical formula per carbon mole, or explicit `carbon_fraction` / `nitrogen_fraction` (sum `≤ 1`, requiring `fraction_source`). Empirical formulas accept `ash_fraction` in `[0, 1)`, storing `r / (1 + r)` for `r` g ash per g ash-free mass. Formula and element fractions are mutually exclusive.
- **Parts (`gives`):** stoichiometric decomposition into other formula-bearing species; elemental and charge sums must balance the parent within `10⁻⁹` relative and absolute tolerance.
- **Derived read properties:** `molar_mass` (g/mol or g/C-mol including ash) and `degree_of_reduction` are computed on read. Published biomass compositions are explicit species rows never auto-selected from a run's organism.

### Organism catalog

The global `organisms` table stores species-level taxa (never sub-species strains) keyed by immutable `code` and unique positive `ncbi_taxonomy_id`. Published reference data joins to organisms by NCBI Taxonomy ID (for example, `escherichia_coli` = `562`, `cricetulus_griseus` = `10029`, `homo_sapiens` = `9606`). Runs store optional `organism_code` and free-text `strain` (database constraint requires an organism whenever a strain is set). Deactivating an organism preserves existing runs; changing `(organism_code, strain)` on a run increments `data_revision` once.

## Units and exact-ratio conversions

Each unit is either a root unit or references a `base_unit_id` of the same `unit_type` (acyclic) with an exact positive rational factor and rational offset (`value_base = value × factor + offset`), stored as reduced integer pairs. Zero or negative factors are refused (`422 conversion_factor_not_positive`) because negative factors invert extrema and censoring directions.

- **Exact arithmetic:** conversions lift the binary64 input to its exact rational value, traverse both base-unit chains in exact rationals, and round once to binary64 at the end (`68 °F → 20 °C` exactly). Binary64 overflow during ingestion refuses the file (`non_finite_value`).
- **Dimensional compatibility:** two units are compatible only if their chains reach the same root. Activity `U/L`, absorbance `AU`, `pH`, mass fraction `g/kg`, volume fraction `mL/L`, bare `%`, and `mol` occupy disjoint trees. Pressure converts `1 mmHg = 0.133322387415 kPa` per [WMO Codes Registry](https://ci.codes.wmo.int/wmdr/unit/mmHg).
- **Rate units:** `scientific_rate_units` explicitly declares `(output_unit_id, numerator_unit_id)` per native hour (null numerator for inverse hours) on identity root outputs; rates are never parsed from unit strings.
- **Assays between moles and grams:** numeric assays convert between the `mM` and `g/L` unit trees via the molar mass of `reported_as` (requiring 1:1 non-H/O stoichiometry) or `species`. Converted rows record `species`, `molar_mass`, and a species-coupled catalog fingerprint. Profiled `NH4+` headers mapped to `ammonia_conc` refuse mass units (`ammonium_mass_basis`) unless the metric reports ammonium.

### Gas-flow molar reference units

Gas flows normalize to `mol/h` (`molar_flow`). Because volumetric gas flow defines molar flow only at a stated temperature and absolute pressure, ten registered reference units convert directly to `mol/h` via `P / (R · T)` with `R = 8.314462618 J/(mol·K)` and `T = t + 273.15 K`:

| Unit (per min; `/h` divides by 60) | Reference state | `mol/h` per `/min` unit |
| --- | --- | --- |
| `NL/min 0°C 1 atm` | `0 °C`, `101.325 kPa` (`22.414 L/mol`) | `2.676902` |
| `SL/min 20°C 1 atm` | `20 °C`, `101.325 kPa` (`24.055 L/mol`) | `2.494272` |
| `SL/min 21.1°C 1 atm` | `21.1 °C`, `101.325 kPa` | `2.484947` |
| `SL/min 25°C 1 atm` | `25 °C`, `101.325 kPa` | `2.452443` |
| `SL/min 20°C 100 kPa` | `20 °C`, `100 kPa` | `2.461655` |

The `mol/h` tree matches exact catalog symbols only (no aliases). Ambiguous volumetric spellings (`L/min`, `Nl/min`, `sL/hr@20°C`, `vvm`) and unitless gas-flow columns stay `explicit_unresolved` until an operator or source profile selects a compatible registered reference unit (`gas_unit_contradicts_header` / `gas_unit_not_molar_flow` on mismatch). Normalized gas-flow channels record a `gas_flow_check` stamp; missing or stale stamps withhold the channel as `gas_flow_unchecked`.

## Unit resolution, evidence, and admission

Unit text extraction trims whitespace, normalizes `µ` (`U+00B5`) to `μ` (`U+03BC`), preserves case (`mS ≠ ms`), and flags text `≥ 50` characters as `explicit_unresolved` to prevent truncation aliasing. Catalog symbols take precedence over aliases.

Persisted `unit_resolution` states are `resolved` (valid unit bound), `absent_default` (metric default applied), `absent` (no unit bound), `explicit_unresolved` (unrecognized source text), and `incompatible` (wrong dimension). Both `explicit_unresolved` and `incompatible` rows are marked `suspect` and excluded from curated storage. Each bound mapping records `unit_origin` (`header`, `profile`, `mapping`, or `metric_default`).

### Scientific admission gates

Before observations enter scientific calculations or readiness, stored channel evidence must pass:

- **Mapping gate.** Creation evidence must record `exact`, `profile` with an approved `source_profile_revision_id` or a verified `specified_schema_digest`, or `mapping_confirmed: true`. The digest identifies the preview checked at upload for that file’s header choices and pinned channel rules. A suggestion alone never supplies that evidence. Unconfirmed fuzzy mappings remain withheld as `mapping_unconfirmed` until confirmed and reprocessed.
- **Absent-unit gate:** channels with no source unit are admitted only when the active pilot catalog plan approves `absent_unit: adopt_canonical` for that metric and canonical unit; otherwise they withhold as `reported_unit_missing`.
- **Catalog fingerprint gate:** stored channel and assay evidence pins a per-metric (or species-coupled) catalog fingerprint. Catalog edits that alter a unit tree, alias, species, or formula stale existing evidence (`unit_evidence_unreviewed`) until reprocessed or restamped. Restamping a converted channel requires at least one finite nonzero witness value.

### Channel binding precedence and reprocessing

Normalization binds each source channel in order: (1) kept mapping (confirmed, `manual`, or operator-selected unit), (2) pinned source-profile channel rule (metric rule or `ignore_reason`: `setpoint`, `controller_output`, `not_wanted`), (3) automatic metric resolver. Editing or confirming a mapping takes effect on the next source reprocess; a scientist curation remap sets `manual` + confirmed and reprocesses immediately.

## Censored assay results

An assay result can store `censoring` (`left` for `< value`, `right` for `> value`, or `NULL`) only on numeric rows without a `measurement_id`. Bounds convert to canonical units like measured numbers, display with open censored markers (`< 10.04`, `> 0.264`), and export beside the value in `assays.csv`. Scalar calculations withhold censored results (`result_censored`), except where [Reactor material balances](reactor-balance.md#left-censored-substrate-assays) or [Experiment effects](study-effects.md) explicitly process censoring bounds.

## Plotted series identity

One plotted series holds observations sharing `(run, acquisition, metric, recorded metric_version, unit, coordinate_view)`. Observations differing in any dimension form distinct series (including observations without a unit). Data reduction operates strictly within a single series.
