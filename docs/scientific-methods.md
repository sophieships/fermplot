# fermPlot scientific methods

Published equations, conventions, and literature references behind fermPlot's scalar,
reactor-balance, off-gas, and bioreactor-scale calculations. Statistical modeling and
design-of-experiments methods live in [`docs/statistical-methods.md`](statistical-methods.md).
Authoritative input schemas, refusal codes, and edge-case rules live in the backend
services and their `@pytest.mark.reference` tests.

## Matching imported time series

[Column matching](column-matching.md) checks a header and its unit before
assigning a metric. A disputed column stays unbound while clear columns import.
Unknown units prevent use of a default even after the metric is confirmed.
Changing the matcher leaves stored bindings, values and the retained scientific
resolver version unchanged.

## Incomplete time-series imports

Calculations withhold channels with missing readings identified during layout import.
See [import methods](import-methods.md) for coverage, number formats, date order,
elapsed time, corrected controller clocks and how omissions affect reported results.

## Calculation approvals

An approval binds a metric to its canonical unit, permitted source units and missing-unit
decision. New installations adopt a missing unit only for pH and OD600. A label that
does not resolve is never a missing unit. Only the reviewed fit, input basis and output
unit can produce a rate. See [installation and review](ops/scientific-readiness.md#first-install-and-upgrades).

The active plan checks each input against the reviewed metric definition, conversion
chains, ambiguous symbol claims, species and rate relationships. Balance target units
and same-sample titer partners also need approval. New units, unambiguous spellings,
descriptions and plausible ranges leave existing inputs approved. Older operator
registrations keep their missing-unit choice across metric-only edits when the live
default still matches. Review never rewrites older observations or repairs their evidence.

## Scalar methods

[Run quantities](contracts/run-quantities.md) and experiment responses use the same evaluators.

Scalar responses (`backend/app/services/scientific_methods.py`) evaluate one catalog metric
from one acquisition per run over a closed time window (`all`, finite interval, phase,
`event_span`, or event instant). Observations are never implicitly pooled across sources or
acquisitions. Responses select `good` observations (optionally `suspect`, never `bad`),
withhold censored assays from numeric aggregates (`result_censored`), and accumulate sums
and moments in exact rationals before a single final binary64 rounding.

A reviewed sensor quality column excludes bad readings before normalization and
marks questionable readings as `suspect`. A missing-value code confirmed during
layout review excludes only the selected measurement cells. Other channels at
the same time retain their readings.

| Method | Definition |
| --- | --- |
| `min:v1`, `max:v1` | Finite extremum; retains tie count and up to eight origin IDs. |
| `sample_mean:v1` | Equal-weight arithmetic observation mean (not time-weighted or replicate-averaged). |
| `last:v1` | Observation at maximum native time (`ambiguous` on timestamp ties). |
| `event_value:v1` | Observation matching an event instant (`exact`, `prior`, `next`, or `nearest` within finite tolerance; `ambiguous` on ties). |
| `rate:v1` | Equal-weight OLS slope over native hours (`linear` on `y`, or `log_linear` on `ln y` for positive ratio-scale units; `n ≥ 3` across `≥ 2` distinct times). |

- **Rate uncertainty and autocorrelation gate (`rate:v1`):** `Sxx = Σ x² − (Σ x)² / n`,
  `Sxy = Σ xy − (Σ x)(Σ y) / n`, `Syy = Σ y² − (Σ y)² / n`, `slope = Sxy / Sxx`,
  `RSS = Syy − Sxy² / Sxx`, `SE = sqrt(RSS / (n − 2) / Sxx)`. Because OLS assumes
  independent residuals, fermPlot requires three distinct times for uncertainty,
  even if repeated observations allow a slope at only two times. The slope stays
  unchanged. With two distinct times the linear model has no
  degrees of freedom to check [lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm).
  The standard error is also withheld (`autocorrelated_residuals`) when lag-1 residual
  autocorrelation `r = Σ(e_i e_{i+1}) / Σ(e_i²) > 2 / sqrt(n)`. The 95% confidence
  interval `slope ± t(0.975, n − 2) · SE` is derived on read and covers fit scatter only.
- **GF07 worked example (`sample_mean:v1`):** for readings `(0 h, 0 g/L)`, `(1 h, 10 g/L)`,
  and `(10 h, 10 g/L)`, `sample_mean:v1` equals `(0 + 10 + 10) / 3 = 20/3 ≈ 6.67 g/L`
  (equal weight per sample), whereas linear-interpolation time averaging gives `9.5 g/L`.
  Run `make ci-gf07` to check [`backend/scripts/gf07.py`](../backend/scripts/gf07.py)
  against [`backend/tests/test_scientific_methods.py`](../backend/tests/test_scientific_methods.py).
- **Titer bases and harvest titer:** `concentration` (g/L broth), `cell_content`
  (`g/g × dry_cell_weight`), `mass_fraction` (`wt% × broth_density (kg/L) × 10`), and
  `active_titer` (activity/volume, disjoint from mass units). For mass fraction, a
  same-sample broth density in g/L is divided by 1,000 to give kg/L before multiplication
  ([BIPM SI prefixes][si-prefixes]). `harvest_titer` uses
  `event_value:v1` (`prior`) against the unique `final_harvest` event (continuous runs
  refuse). A reported detection limit at the closest eligible time withholds the
  result as `result_censored`. The saved evidence preserves its direction and limit.
  A missing conversion partner withholds a selected limit. A genuinely absent
  value can still leave an earlier reading within tolerance. Manual and imported
  samples use the same run clock.
- **Growth-window suggestion:** exponential growth-window suggestion
  (`backend/app/services/growth_window.py`) selects the shortest window of at least
  `min(5, n)` positive points whose log-linear fit spans at least one doubling, adopting
  the five-point minimum from [Hall et al. (2014)][hall-2014].
- **Run comparison:** [comparison methods](contracts/run-comparison.md) describe
  how treatment lines, requested times and saved results use readings. Interpolation
  follows [NIST DLMF 3.3.E14][dlmf-3-3-14] and the summaries follow
  [NIST/SEMATECH][nist-eda352] ([scale][nist-eda356]).

## Reactor material balances

Open-reactor material balances (`backend/app/services/balance/`) follow section 6.1 of
[Doran, *Bioprocess Engineering Principles*, 2nd ed.][doran]. Because feeding, evaporation,
and sampling change working volume, concentration differences are not amounts formed or
consumed, and ratios of concentration differences are not yields.

- **Working volume `V(t)`:** explicitly declared per run (`measured` ungassed volume,
  `weight_over_density` `M(t) / ρ(t)`, `controller`, or `reconstructed` with optional
  gas/evaporation correction). Gassed levels are refused; density defaults (such as
  `1.00 g/mL`) are never assumed. Every balance requires an explicit finite
  `max_bracket_gap_hours` cap.
- **Inventory and net formation (`net_formation:v1`):**
  - Vessel inventory: `n(t) = c(t) · V(t) · φ(t)` (`φ = 1` for broth basis; liquid
    fraction `φ(t) ∈ (0, 1]` for supernatant basis).
  - Net formation over `[t₀, t₁]`:
    `Δn_net = n(t₁) − n(t₀) − (F(t₁) − F(t₀)) + W + (R(t₁) − R(t₀))`, where `F` is
    delivered mass, `R` is non-sample removal (such as off-gas CO₂), and withdrawn mass
    `W` integrates `∫ c(t) φ(t) dVs(t)` by Simpson's rule for a `Vs` channel or sums
    `Σ c(τ) φ(τ) v_τ` for discrete samples and partial harvests. Default event ordering
    treats a reading at `t` as immediately before samples/additions at `t` (`[t₀, t₁)`),
    with a 5% single-draw sample-share warning.
- **Yield (`yield:v1`):** `Δn_formed / Δn_consumed` over the shared observation interval of
  participating assayed species (`non_positive_consumption` if denominator `≤ 0`).
- **Volumetric productivity (`volumetric_productivity:v1`):** follows Doran (2nd ed., 2013)
  using prior harvest concentration at `final_harvest` and pre-harvest working volume
  `V_final`: `final_pre_harvest` (`/ (V_final · Δt)`), `culture_average` (adding back
  samples and partial harvests, `/ ∫ V(t) dt`), `production_phase` (from a chosen start
  event), and `whole_cycle` (`/ (V_final · (Δt + turnaround_hours))`). The
  `final_pre_harvest`, `production_phase` and `whole_cycle` variants add back product
  removed in partial harvests during the calculation interval and exclude product
  removed in analytical samples. Continuous and perfusion runs refuse.
  `∫ V(t) dt` is the trapezoid rule over the merged vessel clock:
  every volume or weight reading, plus the density, off-gas and evaporation readings that
  `V(t)` uses. The gap cap still applies to the volume or weight readings alone. In all
  four variants, volumes after the last of these before `final_harvest` exclude the final
  draw, also when that reading precedes the window. This covers `V_final`, `∫ V(t) dt` and
  the opening volume in `c(t₀) · V(t₀)`. Leaving the draw in the opening volume would raise
  the result by at most `c(t₀) φ(t₀) · v_draw · r / D`, where `D` is the variant's
  denominator above. `r` is `ρ(t_harvest) / ρ(t₀)` for a volume derived from weight and
  density, and 1 for a constant density or a direct or rebuilt volume.
  Leaving out the other readings would change the result by at most the largest relative
  distance of `V(t)` from its chord between volume or weight readings, and by about half
  of that for one intermediate reading (2.44% for a 5% density rise midway).
- **Specific growth rate on amounts (`growth_rate_on_amounts:v1`):** OLS slope over time
  of `y(t) = ln n(t) + Σ [−ln(1 − v_k / V_before,k)] + ∫ dVs / V`, canceling dilution and
  sampling (`dn/dt = μ n − (n / V) dVs/dt`). Reports a 95% slope interval covering fit
  scatter only; other balance methods withhold propagated intervals.
- **Specific rates and viable-cell integrals:** cumulative biomass exposure
  `E(t) = ∫ c_X(t) V(t) dt` (trapezoid rule over merged biomass/volume clocks).
  `specific_rate:v1` fits the equal-weight OLS slope of cumulative net species formation
  (or consumption, with sign reversed when `direction="consumption"`) against `E(t)`
  ([MacDonald et al., 2022][macdonald-2022]); `mean_specific_rate:v1` divides total net
  formation (or consumption, sign reversed) by total `E(t₁)`
  ([Metiner et al., 2026][metiner-2026]). `viable_cell_integrals:v1` reports
  volume-weighted IVCC (`cells·day`) and concentration IVCD (`cells·day/L`).
- **Reported IVCD comparison:** an imported cumulative IVCD is optional, and only its
  change over the calculated window is shown beside the computed IVCD. Each window edge
  needs a reading at that time or two bracketing readings at most `max_bracket_gap_hours`
  apart, compared in whole microseconds; spacing between the edges does not affect the
  change. Otherwise the comparison alone is withheld, with the reason in `reported_reason`
  (`bracket_too_wide` or `no_online_bracket`). When the imported input itself is
  unresolved, such as two eligible acquisitions (`acquisition_ambiguous`), none is chosen:
  the input is listed in `unread_inputs` with empty accounting, and the computed IVCC and
  IVCD stand. The same applies when the imported IVCD and the required inputs have no
  common clock (`native_time_frame_incompatible`), such as separate elapsed-time files
  without a clock alignment. An ambiguous required input, or required inputs without a
  common clock, still refuse the result.
- **Repeat assay pooling:** hierarchical equal-weight averaging (injections → aliquots →
  samples at identical time) in exact rationals; relative spread `(max − min) / |mean|`
  above a declared acceptance limit refuses (`repeats_disagree`) per
  [FDA OOS Guidance (May 2022), §§IV.C.1, V.B.2][fda-oos], and without a limit emits an
  advisory above 10%.
- **Product limits and sample records:** the first timed final harvest bounds
  the run. A product reporting limit that determines either endpoint withholds
  formation, yield, a specific formation rate or productivity. If production
  starts between readings, neither side of its interpolation may be a limit.
  A measured value at induction takes precedence over neighboring limits.
  Include measured harvests independently of the analytical sampling channel.
  Check withdrawals between the actual readings, in the declared sample order.
  An unplaced withdrawal may affect any interval. Incomplete harvests in the
  interval withhold the result or leave a partial mass ledger. Mixed measured
  and incomplete analytical withdrawals require the missing times and volumes
  or a cumulative sampling channel. Where the method permits omitted sampling,
  a wholly unrecorded stream remains labeled as excluded.
- **Left-censored substrate assays (`< LLOQ`):** evaluated across exact `[0, LLOQ]`
  interval endpoints rather than substituting `0` or `LLOQ/2`, following
  [Helsel, *Statistics for Censored Environmental Data*][helsel-2012] and
  [ICH M10][ich-m10]. Joint strict positivity of rate and full-window consumption uses
  fractional-knapsack optimization (Cormen et al., *Introduction to Algorithms*, 3rd ed.,
  §16.2) verified by Lean certificates in [`verification/support/Joint.lean`](../verification/support/Joint.lean).
- **Scope exclusions:** stripped volatile products, CO exchange, continuous/perfusion
  liquid effluent, and propagation of measurement uncertainty through balance formulas.

## Elemental and mass closures

- **Elemental closure (`closure:v1`, net-conversion basis):** for carbon, nitrogen, or
  electrons, each counted species contributes
  `net_i = w_i · (end_i + withdrawn_i + removed_i − start_i − delivered_i)`, with
  `formed = Σ max(net_i, 0)`, `consumed = Σ max(−net_i, 0)`, `closure = formed / consumed`,
  and `unaccounted = consumed − formed`. Electron degree of reduction uses
  `γ = 4C + H − 2O − 3N + 5P + 6S + K + Na + 2Mg + 2Ca − Cl − charge` referenced to CO₂,
  H₂O, NH₃, phosphate, and sulfate, adding net O₂ uptake as `4 mol e⁻ / mol O₂`
  (nitrate-fed runs are outside scope). Ratios are withheld
  (`too_little_consumed_to_judge`) when `consumed < 0.05 · in` while keeping the signed
  deficit.
- **Five-stream boundary:** accounts for start, end, delivered, withdrawn, and gas streams.
  Continuous and perfusion runs return `partial_coverage` (`liquid_outflow`), reflecting
  the unmeasured liquid effluent highlighted by [Hakkaart et al. (2020)][hakkaart-2020].
- **Offline arithmetic receipt:** checks exact rational conservation and
  [IEEE 754-2019][ieee-754] binary64 rounding at the 5% publication boundary; see
  [`verification/support/README.md`](../verification/support/README.md#elemental-closure-receipts).
- **Total broth mass closure (`mass_closure:v1`, inventory basis):** follows
  [Doran, *Bioprocess Engineering Principles*, 2nd ed., §6.1][doran]:
  `calculated_end_mass = start_mass + solutions_delivered + net_O₂_uptake − net_CO₂_release − samples − partial_harvests − evaporation`,
  `mass_closure = calculated_end_mass / measured_end_mass`. A cumulative solution,
  sampling or evaporation total that decreases within the window refuses
  (`decreasing_counter`). Net gas exchange is signed and may decrease.
  Undeclared evaporation leaves the ledger arithmetic unchanged but marks
  coverage as partial. The ledger keeps the calculated ratio and withholds the
  reported closure until an evaporation record or explicit zero is supplied.

## Off-gas exchange, oxygen transfer, and scale

- **Off-gas exchange and RQ (`backend/app/services/balance/kernel/gas.py`):** accepts three
  independent input forms: `composition` (explicit inlet/outlet flows and fractions; air
  composition is never assumed), `rates` (controller OUR/CER integrated over declared
  divisor volume), and `totals` (cumulative O₂ uptake and CO₂ release in grams). Molar RQ
  is net molar CO₂ release divided by net molar O₂ uptake (`non_positive_consumption` when
  net O₂ uptake `≤ 0`). Under `composition`, dry/wet conversion uses measured wet-basis
  water fraction `w` (`y_dry = y_wet / (1 − w)`), and outlet flow `F_out` resolves by
  `measured`, `inert_ratio` (`Σ(F_j z_j) / z_out`), or dry `remainder` per equations
  (1)–(3) of [Kilikian and Jurkiewicz][kilikian]:
  `OUR_vessel = Σ(F_j yO2_j) − F_out yO2_out`,
  `CER_vessel = F_out yCO2_out − Σ(F_j yCO2_j)`. Unit prefixes follow
  [SI Brochure, Table 7][si-table7]; pressure uses `1 mmHg = 0.133322387415 kPa` per
  [WMO Codes Registry][wmo-mmhg].
- **Volumetric oxygen transfer (`kLa`):** freshwater saturation `C₀` and pressure
  correction `F_P` follow [USGS Tech Memo 2011.03, Att. A4][usgs-do] and
  [Benson and Krause (1984)][benson-1984] (extended to `2.0 atm`), giving
  `C*cal = C₀ · F_P · (y_cal / 0.2095) / 31.998` (mmol/L). From the quasi-steady oxygen
  balance `OUR = kLa (C* − C_L)` in [Garcia-Ochoa and Gomez (2009), eqs. (4)–(5),
  (22)–(24)][garcia-ochoa], driving fraction
  `d = y_out (P − u) / [y_cal (P_cal − u)] − DO / 100` (withheld when `d < 0.05` or
  `|dC_L/dt| > 0.05 · OUR`), `kLa = OUR / (d · C*cal)`.
- **OD-to-DCW calibration:** linear run-scoped declaration
  `c_biomass = OD_canonical × g_per_l_per_unit` (broth basis, nonblank provenance note).
  Published literature ranges in `backend/app/db/seeds/od_dry_weight_factors.csv` are
  display context only and never supply an automatic factor.
- **Bioreactor scale descriptors (`N = RPM / 60`, water defaults `ρ = 1,000 kg/m³`, `μ = 0.001 Pa·s` labeled explicitly):**

| Descriptor | Formula | Published basis |
| --- | --- | --- |
| Ungassed power `P` (W) | `Np · ρ · N³ · D⁵` | [Oldshue (1966)][oldshue], [Nienow (2006)][nienow] |
| Power per working volume `P/V` (W/m³) | `P / V` (`V` in m³) | [Oldshue (1966)][oldshue] |
| Impeller tip speed `v_tip` (m/s) | `π · N · D` | [Oldshue (1966)][oldshue] |
| Volumetric gas flow (`vvm`) | `Q / V` (`Q` in L/min, `V` in L) | [Nienow (2006)][nienow] |
| Superficial gas velocity `u_s` (m/s) | `Q_vessel / (π · T² / 4)` (`Q_vessel` at `T_vessel`, `1 atm`) | [Garcia-Ochoa and Gomez (2009)][garcia-ochoa] |
| Impeller Reynolds number `Re` | `ρ · N · D² / μ` | [Oldshue (1966)][oldshue], [Nienow (2006)][nienow] |

## Reproducibility and version constants

See [scientific versions](contracts/scientific-versions.md) for the rules that
keep stored results tied to the calculation and input versions they used.

[si-prefixes]: https://www.bipm.org/en/measurement-units/si-prefixes
[hall-2014]: https://doi.org/10.1093/molbev/mst187
[dlmf-3-3-14]: https://dlmf.nist.gov/3.3.E14
[nist-eda352]: https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
[nist-eda356]: https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm
[doran]: https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles
[macdonald-2022]: https://doi.org/10.1080/19420862.2022.2083465
[metiner-2026]: https://doi.org/10.1007/s00449-026-03370-2
[fda-oos]: https://www.fda.gov/media/158416/download
[helsel-2012]: https://doi.org/10.1002/9781118162729
[ich-m10]: https://ich.org/guidelines/m10/
[hakkaart-2020]: https://doi.org/10.1002/bit.27210
[ieee-754]: https://doi.org/10.1109/IEEESTD.2019.8766229
[kilikian]: https://www.scielo.br/j/bjce/a/hfLW6m7sVJd6xgt4WS794Fh/?lang=en
[si-table7]: https://doi.org/10.59161/AUEZ1291
[wmo-mmhg]: https://ci.codes.wmo.int/wmdr/unit/mmHg
[usgs-do]: https://water.usgs.gov/water-resources/memos/documents/WQ.2011.03.pdf
[benson-1984]: https://doi.org/10.4319/lo.1984.29.3.0620
[garcia-ochoa]: https://doi.org/10.1016/j.biotechadv.2008.10.006
[oldshue]: https://doi.org/10.1002/bit.260080103
[nienow]: https://doi.org/10.1007/s10616-006-9005-8
