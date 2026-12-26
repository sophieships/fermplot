# Scientific scalar and balance specifications

Versioned specifications and evaluation rules for scalar responses (`ScientificSpecV1`) and multi-input reactor balance responses (`ScientificSpecV2`).

## Scalar specification (`ScientificSpecV1`)

A scalar specification selects one catalog metric, one source kind (`measurements` or `assay_results`), one acquisition per run, a time window, quality eligibility, a calculation method, and an explicit output unit identity. Unknown fields and parameters fail validation.

- **No implicit pooling:** observations are never automatically combined across sources or acquisitions.
- **Quality:** responses select `good` observations, optionally including `suspect`; `bad` observations are always excluded. Missing values (`NULL`, `NaN`) are never replaced by zero; selected infinities return `incompatible`.
- **Output unit identity:** requires both `unit_id` and strict boolean `dimensionless` (default `false`). A catalog UUID requires `dimensionless: false`; `unit_id: null` requires `dimensionless: true`. Null or unknown units never imply dimensionlessness; explicit dimensionless approval is proven by the resolver.
- **Acquisition and window selectors:** bind explicitly per run or resolve via a unique selection policy (`unique_eligible_acquisition:v1`, `unique_event_kind:v1`). A missing explicit binding returns its binding-missing reason; contradicting an explicit binding is a caller error.
- **Clock frame compatibility:** a `source_relative` acquisition resolves a phase or event window only through a declared clock alignment on its data source (`source-interpretation.md`). Absolute events additionally require a **declared** (never derived) run time origin; otherwise resolution returns `native_time_frame_incompatible`. Upload timestamps never anchor a clock.
- **Censored assays:** left- and right-censored assay results are withheld after acquisition selection (`result_censored`) so they never govern acquisition selection or enter numeric means/slopes. Directional `censoring_bounds` (`left_count`, `largest_left_limit`, `right_count`, `smallest_right_limit`) over quality- and window-selected rows are retained in previews, manifests, and matrix cells so [Experiment effects](study-effects.md) can decide when a measured extremum is exact.
- **Outcomes and accounting:** results classify as `value`, `missing`, `incompatible`, or `ambiguous`; only `value` carries a scalar. Observation counts partition strictly by precedence: `quality_excluded`, `missing_value`, `untimed`, `outside_window`, `non_finite`, (`nonpositive` for log rates), `included`. Time comparisons treat supplied binary64 coordinates as exact rationals without interpolation, resampling, or display rounding.

### Scalar methods

Every method requires at least one eligible observation (`rate:v1` requires at least three). Windows are `all`, inclusive finite interval, closed phase, closed `event_span` (`event_span_reversed` if end precedes start), or event instant (`event_value:v1` only).

| Method | Rule |
| --- | --- |
| `min:v1`, `max:v1` | Finite extremum. Equal extrema retain the scalar, full tie count, and up to eight origin IDs. Untimed observations are allowed in `all` windows. |
| [`sample_mean:v1`](#gf07-mean-concentration) | Equal-weight arithmetic observation mean with exact rational accumulation and one final binary64 rounding (not time-weighted or replicate-averaged). Untimed observations are allowed in `all` windows. |
| `last:v1` | Observation at maximum native time. Multiple observations at that time are `ambiguous` even when values agree. An untimed eligible observation in an `all` window returns `incompatible`. |
| `event_value:v1` | Matches relative to an event instant: `exact` (zero tolerance), `prior` (latest `t ≤ t_event`), `next` (earliest `t ≥ t_event`), or `nearest` (minimum `|t − t_event|`). Non-exact tolerances are finite, positive, and inclusive. Ties at the winning instant or distance are `ambiguous`. |
| `rate:v1` | Ordinary least-squares slope over native hours (`fit: linear` or `log_linear`) with required `input_basis` and catalog rate `output` unit. |

#### GF07 mean concentration

One acquisition has three `good` concentration readings. The `all` window includes all three and excludes none.

| Elapsed time (h) | Concentration (g/L) |
| ---: | ---: |
| 0 | 0 |
| 1 | 10 |
| 10 | 10 |

**What was the mean of the samples?** `sample_mean:v1` gives each reading equal weight.
The mean is (0 + 10 + 10) / 3 = **20/3 g/L** (about 6.67 g/L).

**What was the mean over the ten hours?** Assume the concentration changes linearly between readings.
It averages 5 g/L in the first hour and 10 g/L for the next nine.
The time-weighted mean is (5 × 1 + 10 × 9) / 10 = **9.5 g/L**.
The low initial reading gets a third of the weight even though the concentration stays at 10 g/L for nine hours under this assumption.
Use the first mean to describe a randomly chosen sample and the second to describe a randomly chosen instant if linear interpolation is appropriate.

Run the [marimo example](../../backend/scripts/gf07.py) with `make ci-gf07` from the repository root.
The target uses uv to install the locked Python test dependencies, including marimo.
It checks the evaluator against the [GF07 reference](../../backend/tests/test_scientific_methods.py) without a database.
To view the worked example in a browser, run `uv run --locked --no-dev --group test marimo edit scripts/gf07.py` from `backend`.

### Windowed rates (`rate:v1`)

`rate:v1` fits `y` (or `ln(y)` for `log_linear`) against native hours `x` with an intercept. Linear slopes depend only on the input basis numerator per hour; affine offsets shift the intercept only. `log_linear` requires an approved ratio-scale basis with positive conversion factors and zero composed offsets (`log_unit_incompatible` otherwise) and excludes nonpositive values (`nonpositive`).

- **Minimum data:** at least `n = 3` finite timed observations (`insufficient_rate_observations` if `n < 3`) across at least two distinct times (`degenerate_rate_time` otherwise). Repeated timestamps enter as independent equal-weight points.
- **Exact moments:** `Sxx = Σ x² − (Σ x)² / n`, `Sxy = Σ xy − (Σ x)(Σ y) / n`, `Syy = Σ y² − (Σ y)² / n`, evaluated in exact rationals and rounded once to binary64. `slope = Sxy / Sxx`; `R² = Sxy² / (Sxx · Syy)` for `Syy > 0` (else `constant_response`).
- **Standard error and autocorrelation gate:** `RSS = Syy − Sxy² / Sxx`, `SE = sqrt(RSS / (n − 2) / Sxx)` (with `n − 2` degrees of freedom). Lag-1 residual autocorrelation `r = Σ(e_i e_{i+1}) / Σ(e_i²)` is computed in time order (ties broken by ascending value). Because least squares assumes independent residuals, `SE` is withheld (`autocorrelated_residuals`) when `r > 2 / sqrt(n)` (one-sided; note that no residual vector exceeds this bound for `n ≤ 5`).
- **Confidence interval:** `slope ± t(0.975, n − 2) × SE` is derived on read (`rate_interval`) rather than retained in bit-exact evidence, and covers scatter about the linear fit only.

### Titer and harvest titer

A titer response declares `input.titer_basis`, matching its metric's quantity kind:

| Basis | Input quantity | Reported titer |
| --- | --- | --- |
| `concentration` | Product mass per liter of broth | Mass concentration (`g/L`) |
| `cell_content` | Product mass per dry cell mass (`g/g`) | Cell content × same-sample `dry_cell_weight` (`g/L`) |
| `mass_fraction` | Product `wt%` in broth | `wt% × broth_density (kg/L) × 10` (`g/L`) |
| `active_titer` | Activity per volume (for example, `U/mL`) | Activity concentration (disjoint from mass unit trees) |

Partner assays (`dry_cell_weight` or `broth_density`, or a positive constant `input.density_kg_per_l` for `mass_fraction`) follow the response's quality filter (`titer_partner_missing` or `titer_partner_ambiguous` if absent or non-unique).

**Harvest titer (`harvest_titer`):** uses `event_value:v1` with `prior` direction against the unique `final_harvest` event, requiring a `product`-role metric. Default tolerances (`event_value_tolerance_by_source:v1`) are `4 h` for assays, `10 min` for DO/pH/temperature time series, and `1 h` for other time series. Continuous runs return `harvest_continuous_run`.

## Multi-input balance specification (`ScientificSpecV2`)

`ScientificSpecV2` evaluates open-reactor quantities from [Reactor material balances](reactor-balance.md), [Elemental and mass closures](reactor-closure.md), and [Off-gas exchange](reactor-gas.md). Working volume comes from the run's volume declaration (specifying `inputs.volume` is refused with `volume_from_run`). Every balance spec requires a finite nonnegative `max_bracket_gap_hours` and accepts `all`, `interval`, `phase`, or `event_span` windows.

| Method | Required roles | Optional roles | Output unit |
| --- | --- | --- | --- |
| `net_formation:v1` | `concentration` | `sampled_volume`, `delivered` | `g` |
| `volumetric_productivity:v1` | `concentration` | `sampled_volume`, `delivered` | `g/(L·h)` |
| `yield:v1` | `formed_concentration` (or `formed_optical_density`), `consumed_concentration` | `sampled_volume`, `formed_optical_density`, `formed_delivered`, `consumed_delivered` | `g/g` |
| `growth_rate_on_amounts:v1` | `concentration` | `sampled_volume` | `1/h` |
| `specific_rate:v1`, `mean_specific_rate:v1` | `species`, `biomass` | `sampled_volume`, `delivered` | `g/(g·h)`, `pg/cell/day`, or `pmol/cell/day` |
| `viable_cell_integrals:v1` | `biomass` | None | `cells·day` (IVCC), `cells·day/L` (IVCD) |
| `closure:v1` | None (declares top-level `species` list) | `sampled_volume` (plus top-level `gas`, `absent_gases`) | `mol/mol` |
| `mass_closure:v1` | None | `sampled_volume` (plus top-level `gas`, or `oxygen_uptake`, `carbon_dioxide_release`) | `g/g` |

### Balance input rules

- **Role validation:** each role's metric must match its required quantity kind and species consistency (for example, formed and consumed yield species must differ; molar metrics require a catalog formula). Calculation bases are fixed (`g/L` for concentration, `g` for delivered/removed mass, `L` for sampled volume, canonical unit for optical density).
- **Biomass from optical density:** when a yield or closure names both dry weight and optical density, dry weight takes precedence if its acquisition resolves or fails for any reason other than `acquisition_none_eligible`. Otherwise optical density converts via the run's [OD calibration](run-calibrations.md) (`calibration_missing` if undeclared).
- **Repeat assay pooling (`balance_repeat_mean:v1`):** admitted quantitative assays carrying sample identity at one timestamp average hierarchically with equal weight at each level (injections within aliquot, aliquots within sample, samples at the same time) in exact rationals. Withholding excessive replicate spread follows [FDA OOS Guidance (May 2022), sections IV.C.1 and V.B.2](https://www.fda.gov/media/158416/download). Relative spread `(max − min) / |mean|` above a declared acceptance limit refuses (`repeats_disagree`); without a limit, spread above `10%` emits an advisory. Readings without sample identity at identical times return `repeated_time`.
- **Volumetric productivity:** `final_pre_harvest`, `culture_average`, and `whole_cycle` (requiring nonnegative `turnaround_hours`) require an `all` window; `production_phase` requires an `event_span`. `product_matrix` defaults to `broth` (`supernatant` requires a run liquid fraction).
- **Closures:** `closure:v1` declares `element` (`carbon`, `nitrogen`, or `electrons`) and a nonempty `species` list. Measured entries omit `sort`. Unmeasured entries declare `flow_only` or `unassayed`.
- **Intervals:** `growth_rate_on_amounts:v1` reports a 95% slope interval covering fit scatter only; net formation, yields, specific rates, and closures withhold uncertainty intervals (`not_propagated_through_balance`).

### Gas form

`from_run_declaration` reads each run's rig from its workspace-scoped [off-gas source](run-data.md#off-gas-source) when the closure uses gas exchange. It applies the same calculation as inline `composition`. Nitrogen closures skip run gas declarations and their inputs. For closures that use the declaration, a missing declaration returns `gas_source_missing` with the run named, and an unusable declaration returns `gas_source_invalid` with the failing field.

The response editor defaults new closure specs to `from_run_declaration` for a nonempty cohort in which every nonarchived home run and current nonarchived reference run has a declaration. Saved specs keep their gas form until revised. The API accepts explicit `composition`, `rates`, and `totals` forms. Declared inlet and outlet flows bind only `mol/h` process-flow metrics.

### Balance outcome classification

The balance kernel and run-fact refusal outcomes are defined in `backend/app/services/balance/evaluator/results.py`. Common balance outcomes include the following.

| Outcome | Reason codes |
| --- | --- |
| `missing` | `no_volume_channel`, `no_online_bracket`, `bracket_too_wide`, `insufficient_observations`, `no_shared_interval`, `inoculation_event_missing`, `opening_amount_missing`, `analytical_withdrawal_missing`, `non_positive_amount`, `no_offline_bracket`, `gas_basis_unresolved`, `gas_source_missing`, `partial_coverage`, `calibration_missing` |
| `incompatible` | `non_positive_consumption`, `non_positive_volume`, `decreasing_counter`, `gassed_level`, `out_of_range`, `non_positive_outlet_inert`, `non_positive_input`, `gas_source_invalid`, `bottle_reversal`, `repeats_disagree`, `non_finite_value` |
| `ambiguous` | `repeated_time`, `delivered_twice` |

## Versioning and freshness digests

Implementation digests are SHA-256 hashes of explicit version strings (`EVALUATOR_VERSION`, `RESOLVER_VERSION`, per-method `BALANCE_METHODS` versions, and `BALANCE_RESOLVER_VERSION`). Effects records the corresponding independent or split-plot version (`INDEPENDENT_MODEL_VERSION` or `STUDY_MODEL_VERSION`) in the inputs digest. Changes to comments and dependencies alone leave stored results current. When a scientific regression baseline changes, increase the corresponding version (`make ci-scientific-versions`). Prior results become stale with `method_changed` or `resolver_changed`.

Each published result also records two canonical SHA-256 input digests:

- **Catalogue digest:** hashes the metric(s), unit conversion trees, colliding aliases, species/parts definitions, and (for balances) recipe units and species. Changes mark the result `catalogue_changed`.
- **Approval digest:** hashes the metric's active pilot plan approvals (canonical/source unit IDs, absent-unit rule, rate fit/basis approvals, conversion fixtures). Changes mark the result `plan_changed`.
