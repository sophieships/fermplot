# Reactor material balances

Unsteady-state material balances for open fed-batch and batch bioreactors, following section 6.1 of [Doran, *Bioprocess Engineering Principles*, 2nd edition](https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles). Because feeding, evaporation, and sampling alter vessel volume, concentration differences do not equal amounts formed or consumed, and ratios of concentration differences are not yields.

All series enter the balance in canonical units (`g`, `L`, `h`) on monotonic clocks with finite values.

## Vessel state and inputs

A reactor record contains:

- **Working volume `V(t)`:** gas-free broth volume in liters, paired with its declared source.
- **Analytical withdrawals:** optional cumulative sampled volume `Vs(t)` in liters or discrete `(time, liters)` draw events.
- **Harvests:** discrete `(time, liters)` partial and final harvest events. The first timed final harvest closes the balance window.
- **Species concentrations `c(t)`:** mass per liter of broth, or per liter of liquid when paired with a liquid fraction `φ(t)` (liters of liquid per liter of broth, in `(0, 1]`).
- **Delivered mass `F(t)`:** optional cumulative grams or discrete `(time, grams)` additions per species. Solution channels and stated additions for the same species sum over their shared coverage span.
- **Initial charges:** optional `(time, grams)` opening charges (batch medium, inoculum), counted in the opening state rather than in delivered mass.
- **Non-sample removals `R(t)`:** optional signed cumulative grams leaving the vessel outside liquid withdrawals (such as net CO₂ in off-gas).
- **Unmeasured species sort:** `flow_only` (zero vessel inventory, such as O₂ or CO₂) or `unassayed` (added without concentration assay, such as yeast extract). A missing concentration is never treated as zero.

Without a cumulative sampling channel, an analytical draw missing its time or volume sets the analytical withdrawal source to `not_supplied`. Complete harvest records remain available to the balance. The matrix and preview mark net formation that excludes analytical samples when their records are incomplete. A measured zero or a cumulative sampling channel needs no such warning.

### Working volume sources

A run declares at most one working volume source. There is no default; a run without a declaration returns `no_volume_channel`.

| Source | Required input | Rules |
| --- | --- | --- |
| `measured` | Volume channel (`ungassed_volume` or `gassed_level`), optional density and evaporation | `gassed_level` is refused (`gassed_level`) because gas hold-up inflates apparent volume. |
| `weight_over_density` | Tared broth-mass channel (`broth_mass_tared: true`) and positive density in g/L, optional evaporation | `V(t) = M(t) / ρ(t)`. Mass and density interpolate independently at `t`. |
| `controller` | Controller-computed volume channel | Used as reported; cannot carry density or evaporation corrections. |
| `reconstructed` | Reconstructed volume channel, `gas_and_evaporation` (`counted` or `not_counted`), optional density and evaporation | When `not_counted`, applies `V(t) − (CO₂_out(t) − O₂_in(t) + evap(t)) / ρ(t)` where inputs cover `t`. |

Density is declared as a measured series, a measured value over an inclusive `[start_hours, end_hours]` range, or a positive constant with a nonblank provenance string. There is no default density (`1.00 g/mL` is never assumed). For reconstructed volume corrections, the declared density takes precedence over the run's `broth_density` channel; missing correction inputs leave the supplied volume unchanged and record a `volume_warning`. Evaporation is declared as a nondecreasing cumulative gram series or a nonnegative constant rate in `g/h` (default zero if undeclared).

### Solutions and feed deliveries

A run can declare named liquid solutions with ordered composition lines. Each line specifies a species or ingredient (mass fraction, mass per volume, molarity requiring a catalog formula, or volume fraction requiring ingredient density) or a nested same-run stock solution by volume fraction without cycles. Mass fractions in a recipe must not exceed 1, and all recipes on a run must agree on `used_by_cells` for any shared species.

A solution is delivered either via one time-series channel or via discrete stated additions (defaulting to `initial_charge` at `t ≤ 0` and `addition` at `t > 0`):

- **Cumulative mass or volume channels:** must be nondecreasing over the balance interval (`decreasing_counter` on any drop).
- **Bottle scale channels:** compute mass delivered as mass lost since the first reading, resetting tare at each declared bottle-change time (`change_hours`, strictly increasing). Within one bottle, an upward jump below `resolution_g` holds the delivered total; a jump at or above `resolution_g` returns `bottle_reversal`.
- **Feed rate channels:** integrate by the trapezoid rule from zero at the first reading, scaled by `rate_basis`. `vessel` uses the logged whole-vessel rate, `current_volume` multiplies by `V(t)` at each rate reading, and `initial_volume` multiplies by `V(t_inoc)` at the unique timed inoculation event (`inoculation_event_missing` if absent or repeated).
- **Basis conversions:** converting between weighed (per-gram) and volumetric (per-liter) delivery requires the solution's declared density (`solution_density_missing` if absent).

If both an explicit spec `delivered` role and a run solution supply the same species, the balance returns `delivered_twice`. Disjoint delivery channels for one species return `solution_deliveries_disjoint`.

## Clocks, event ordering, and gap caps

Each input series is read on its own clock. Online series (`V`, `Vs`, `F`, `R`, cumulative gas, evaporation) are linearly interpolated at each concentration observation time; a time outside `[first, last]` returns `no_online_bracket`. Offline density and liquid-fraction series interpolate linearly without a gap cap and return `no_offline_bracket` outside their bounds or `out_of_range` if `≤ 0` (or `φ > 1`). Repeated timestamps within any online series return `repeated_time`.

**Gap cap.** Every balance specification supplies a finite nonnegative `max_bracket_gap_hours` with no default. Any consecutive online segment wider than this cap that an interpolation or integral crosses returns `bracket_too_wide` with the segment bounds. Specifically, the cap governs:

- the bracketing segment around any interpolated online point lookup (exact hits use no segment);
- every `Vs` segment overlapping the interval for channel withdrawal integrals `W`;
- every `V` and `Vs` segment spanning fitted observations for channel growth corrections (and the `V` segment around each listed sample);
- every feed-rate segment integrated for rate deliveries.

Because `F(t₁) − F(t₀)` and `R(t₁) − R(t₀)` interpolate only at interval endpoints, interior segments of `F` and `R` are not gap-capped.

**Event ordering at coincident timestamps.** By default (`sample_order_default:v1`), a reading at time `t` represents the vessel state immediately before samples and additions at `t`, so listed events on `[t₀, t₁]` are counted in `[t₀, t₁)`. When the volume source profile declares `reading_after_sample`, listed events are counted in `(t₀, t₁]`.

When an amount balance uses the default, retain distinct sample times coincident with volume readings and listed withdrawals at the actual balance boundaries. Count a time only once even when both clocks coincide. Count stated additions for the participating species at those boundaries separately. An assay between volume readings can set a boundary. For an endpoint difference, interior additions and initial charges do not depend on the order. Productivity always closes before the final harvest.

*Reference example.* For volumes `2.000`, `1.900`, `1.800 L` and product concentrations `1.0`, `3.0`, `5.0 g/L` at `0`, `10`, `20 h` with three `0.100 L` draws at those times, net formation is `9.0 − 2.0 + 0.4 = 7.400 g` under `reading_before_sample` and `9.0 − 2.0 + 0.8 = 7.800 g` under `reading_after_sample`.

**Analytical sample share warning.** A single listed analytical draw exceeding 5% of pre-draw working volume (`sample_share_warning:v1`) emits a warning with its time and fraction; exactly 5% does not warn.

## Balance quantities

### Inventory and net formation

Amount in vessel at time `t`:

```text
n(t) = c(t) · V(t) · φ(t)        (φ = 1 for broth-basis concentration)
```

Net formation over `[t₀, t₁]`:

```text
Δn_net = n(t₁) − n(t₀) − (F(t₁) − F(t₀)) + W + (R(t₁) − R(t₀))
```

where `W` is withdrawn mass: `∫ c(t) φ(t) dVs(t)` integrated exactly on piecewise-linear segments by Simpson's rule for a `Vs` channel, or `Σ c(τ) φ(τ) v_τ` for discrete samples and partial harvests. Net consumption is `−Δn_net`.

*Worked example.* Glucose at `10 g/L` in `2.000 L` at inoculation (`20.000 g`) and `5 g/L` in `2.050 L` at end (`10.250 g`), with `0.050 L` of `400 g/L` feed (`20.000 g`) and no withdrawals, gives net formation `10.250 − 20.000 − 20.000 = −29.750 g` (`29.750 g` consumed).

For **run formation** (`net_formation:v1`), the balance closes at the last admitted assay in the window or the first timed final harvest (whichever is earlier), and requires a unique timed inoculation (`inoculation_event_missing` otherwise). Opening inventory resolves in strict precedence:

- **1. Measured (`opening_assay_window:v1`):** first admitted assay within `[t_inoc, t_inoc + 4 h]` inclusive, anchoring the interval start at that draw.
- **2. Declared zero:** explicit zero declaration on the run with actor and reason.
- **3. Supplied later (`opening_substrate_supplied_later:v1`):** zero at inoculation for a catalog substrate with no positive initial charge whose first positive delivery occurs strictly after inoculation.

Without one of these three sources, run formation returns `opening_amount_missing`.

### Yield

Yield (`yield:v1`) is the net formation of one species divided by the net consumption of another over their **shared interval**. The shared interval runs from the first to the last time within the requested window at which every participating assayed species is observed (`no_shared_interval` if fewer than two shared times exist). A scalar yield requires positive consumption (`non_positive_consumption` otherwise).

### Volumetric productivity

Volumetric productivity (`volumetric_productivity:v1`, in `g/(L·h)`) follows Doran (2nd ed., 2013). Every variant uses the prior harvest concentration at or before the `final_harvest` event and closes at the pre-harvest working volume `V_final` immediately before the final withdrawal.

| Variant | Interval | Withdrawn mass added back | Denominator |
| --- | --- | --- | --- |
| `final_pre_harvest` | Inoculation to final harvest | Earlier partial harvests | `V_final · Δt` |
| `culture_average` | Inoculation to final harvest | Analytical samples and earlier partial harvests | `∫ V(t) dt` (trapezoid rule over recorded readings) |
| `production_phase` | Selected start event to final harvest | Earlier partial harvests in interval | `V_final · Δt` |
| `whole_cycle` | Inoculation to final harvest | Earlier partial harvests | `V_final · (Δt + turnaround_hours)` |

All variants except `whole_cycle` carry the label *"excludes turnaround."* Continuous and perfusion runs return `productivity_outflow_missing`. Missing final harvest gives `event_missing`; missing positive timed final withdrawal gives `final_harvest_withdrawal_missing`; a `supernatant` matrix without a run liquid fraction gives `liquid_fraction_missing`.

Sample share is the analytical volume withdrawn from inoculation to final harvest divided by `V_final`. A cumulative sampled-volume channel replaces the listed analytical draws. Without that channel, a draw missing its time or volume makes the share unknown. The three variants that count only harvests retain their values with `sample_share: null`. The `culture_average` numerator needs the withdrawn product mass, so the result is `missing` with `analytical_withdrawal_missing` for `sampled_volume`. A complete empty list or a channel recording no withdrawals gives a share of zero.

*Reference cases.*
- **Batch:** `1.000 L`, `0` initial product, `+0.5 g/(L·h)` for `20 h`, four `0.050 L` samples at `4, 8, 12, 16 h` (`V_final = 0.800 L`) → `final_pre_harvest = 0.500000 g/(L·h)` and `culture_average = 9.0 / 18.0 = 0.500000 g/(L·h)`.
- **Fed-batch:** opening product `0.50 g`; `0.10 L` samples at `10, 20, 30 h` (`2, 6, 10 g/L`); `0.40 L` partial harvest at `30 h` (`4.0 g`); `V_final = 2.40 L` at `40 h` (`14.0 g/L`). Pre/post-draw volume readings `(0, 2.00)`, `(10, 2.10)`, `(10+1/60, 2.00)`, `(20, 2.20)`, `(20+1/60, 2.10)`, `(30, 2.70)`, `(30+1/60, 2.20)`, `(40, 2.40)` give `final_pre_harvest = 37.1 / 96 = 0.386458 g/(L·h)` and `culture_average = 38.9 / 88.4975 = 0.439560 g/(L·h)`. Sample share is `12.5%`, `production_phase` from `10 h` is `33.4 / 72 = 0.463889 g/(L·h)`, and `whole_cycle` with `6 h` turnaround is `37.1 / 110.4 = 0.336051 g/(L·h)`.

### Specific growth rate on amounts

Specific growth rate (`growth_rate_on_amounts:v1`, in `1/h`) is the ordinary least-squares slope against time of the withdrawal-corrected log amount:

```text
y(t) = ln n(t) + Σ [−ln(1 − v_k / V_before,k)] + ∫ dVs / V
```

summing over listed withdrawals (`v_k < V_before,k`, returning `non_positive_volume` otherwise) and integrating continuous sampling channels from the first fitted observation. This follows `dn/dt = μ n − (n / V) dVs/dt`: feed dilution does not mask growth and sampling does not mimic death, while liquid fraction `φ` cancels in `v / V`. Nonpositive observations are excluded; fewer than three positive observations refuse. Delivered biomass is not subtracted (cell recycle or seed transfer reads as apparent growth).

For `weight_over_density`, the continuous correction integrates `(ρ(t) / M(t)) dVs(t)` using the independently linear mass and density on the merged mass, density, and sampling clocks.

*Reference case.* With `M(t) = 2000 + 2.5t` g, `ρ(t) = 1000 + 50t` g/L, and `Vs(t) = 0.2t` L, the integrated correction at 2 h is `0.2097337804079392`. Concentrations of `5`, `4.732924914516268`, and `4.44827967538489` g/L at 0, 1, and 2 h give zero corrected growth.

### Specific rates and viable-cell integrals

Over the overlap of usable species and biomass observations in the window, cumulative biomass exposure `E(t)` integrates in-vessel biomass amount `X(t) = c_X(t) · V(t)` by the trapezoid rule over merged biomass and volume times. Exposure has units of `g·h` on a mass basis or `cells·h` on a viable-cell count basis.

A zero biomass amount at a knot contributes a finite trapezoid to `E(t)`. Both specific-rate methods return `non_positive_amount` for a negative amount at any knot or a nonpositive total exposure over the window.

- **`specific_rate:v1`:** equal-weight ordinary least-squares slope of cumulative net species formation (or consumption, with sign reversed) against `E(t)` at species observation times (minimum 3 observations), following [MacDonald et al. (2022)](https://doi.org/10.1080/19420862.2022.2083465).
- **`mean_specific_rate:v1`:** total net species change divided by total exposure `E(t₁)`, following [Metiner et al. (2026)](https://doi.org/10.1007/s00449-026-03370-2).
- **Units:** `g/(g·h)` on a mass basis; `pg/(cell·day)` (mass product) or `pmol/(cell·day)` (molar product) on a count basis.
- **`viable_cell_integrals:v1`:** reports IVCC (`cells·day`, in-vessel volume-weighted exposure) as scalar and IVCD (`cells·day/L`, concentration integral without volume weighting), alongside imported cumulative IVCD delta where bracketed.

For `specific_rate:v1`, a nonzero stated addition of the fitted species can coincide with an interior species observation. Switching the order changes the cumulative amount at that observation alone. Count each such time once when retaining the default order. Exclude observations at the mean fitted exposure because their slope weight is zero. For `mean_specific_rate:v1`, only additions at the interval boundaries require an order.

*Event order example.* Volume is 1 L at 0 and 3 h and biomass stays at 1 g/L. Species concentrations are 1, 2 and 4 g/L at 0, 1 and 3 h. With a 1 g addition at 1 h, the fitted rate is 9/14 if the reading precedes the addition and 5/7 if it follows. The mean rate is 2/3 in both cases.

If `E(t)` is zero at every species observation used in the fit and total exposure is positive, `specific_rate:v1` returns `incompatible` with `degenerate_rate_time` and `mean_specific_rate:v1` returns a value.

*Discretization reference.* Over one exact exponential doubling (`5 × 10⁸` to `1 × 10⁹` cells over `24 h`), the trapezoid rule gives `1.8000 × 10¹⁰ cells·h` versus the exact exponential integral `(X₂ − X₁)Δt / ln(X₂ / X₁) = 1.7312 × 10¹⁰ cells·h` (+4.0%).

### Left-censored substrate assays

For substrate net formation, yield consumption, and specific consumption rates, left-censored assays (`< LLOQ`) are evaluated over `[0, LLOQ]` rather than substituted by zero or half-LLOQ, following [Helsel, *Statistics for Censored Environmental Data*](https://doi.org/10.1002/9781118162729) and [ICH M10](https://ich.org/guidelines/m10/). Censored assays cannot establish a measured opening amount.

The evaluator computes exact interval endpoints across the extreme assignments (`0` vs `LLOQ`) of each censored assay. When censoring changes the result, the outcome is `bounded` (`residual_below_quantification_limit`) with both endpoints (null if unbounded in that direction, such as a yield whose denominator spans zero). A `display_value` is reported only when both endpoints agree to four significant figures and the rounded number is finite; the endpoints are kept either way. If consumption cannot be positive across the interval, yield returns `non_positive_consumption`.

For net formation and yield, take differences between finite endpoint values in exact arithmetic. A rounded difference can erase a small positive denominator when the other endpoint is large and negative. A scalar yield outside the finite range returns `out_of_range`.

For both specific rate methods, compute net formation from one opening amount, one closing amount and the material transferred between them. A sum of net changes between observations would read each interior amount twice and leave a rounding residue. For the fitted slope, count exposure and formation from the first fitted observation. A window can open between two assays, and its opening amount does not change the slope.

Both methods use the shortest decimal representation of each admitted number. Apply the cell count conversion factor in rational arithmetic when computing exposure. Compute the weights for known and censored readings together. Each observation contributes its concentration times its weight. A transfer contributes to every later amount, so its weight is the sum of their weights.

For a sampled-volume segment of size `ΔVs`, Simpson's rule assigns the two endpoint concentrations weights `ΔVs (2φ₀ + φ₁) / 6` and `ΔVs (φ₀ + 2φ₁) / 6`. Distribute each interpolated concentration's weight between the readings bracketing it.

Combine all uses of each reading before multiplying by its reporting limit. Convert each rate endpoint to the reporting unit before rounding to double precision. A nonzero reported value or endpoint that rounds to zero returns `out_of_range`.

One assignment of the censored readings must give both a strictly positive consumption rate and strictly positive full-window consumption. An assignment can lie inside the intervals. Test both signs in exact arithmetic. If no such assignment exists, return `non_positive_consumption`.

If both maxima are positive, start at the maximum rate and maximize the total among assignments with that rate. If the total is negative, vary readings with opposing effects in order of least rate loss per unit of total gained. Use a fraction of the last change to reach zero total. This fractional knapsack rule maximizes the rate at zero total (Cormen et al., *Introduction to Algorithms*, 3rd ed., §16.2). A strictly positive rate there allows a further move to positive total. Simultaneous contact at zero alone fails the test.

Keep the full rate range, including endpoints that fail the sign test. Equal reported endpoints give a scalar unless full-window consumption can be both positive and nonpositive. In that case retain `bounded` even for equal endpoints. Display equal bounds as “Bounded at” the common number and exclude them from scalar means. Include each censored reading with nonzero rate weight in the evidence. When the full-window sign is uncertain, also include each censored reading with nonzero total weight, including readings used only to interpolate the window boundary.

An endpoint above the finite range in magnitude returns `non_finite_value` before conversion and `out_of_range` after it. Return `out_of_range` if any assignment puts an evaluated inventory, sampled or delivered total, or full-window net amount outside the finite range.

If the common denominator of interpolated biomass amounts exceeds 8192 bits, round those amounts to double precision before integrating exposure. Return `out_of_range` if this rounds a nonzero amount to zero or if a concentration weight needs a denominator longer than 8192 bits. Running totals of transfers, net amounts and unscaled endpoints allow up to 65,536 denominator bits before returning `out_of_range`.

## Scope exclusions

Material balances do not account for volatile products stripped in off-gas, carbon monoxide exchange, continuous liquid outflow (chemostat/perfusion effluent), or error propagation of volume/assay uncertainty into net formation, yields, or closures.
