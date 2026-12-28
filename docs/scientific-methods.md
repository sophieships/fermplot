# fermPlot scientific methods

Published equations, conventions, and literature references behind fermPlot's scalar,
reactor-balance, off-gas, scale, and experiment-effects calculations. Authoritative input
schemas, refusal codes, and edge-case rules live in the backend services and their
`@pytest.mark.reference` tests.

## Scalar methods

Scalar responses (`backend/app/services/scientific_methods.py`) evaluate one catalog metric
from one acquisition per run over a closed time window (`all`, finite interval, phase,
`event_span`, or event instant). Observations are never implicitly pooled across sources
or acquisitions. Responses select `good` observations (optionally `suspect`, never `bad`),
withhold censored assays from numeric aggregates (`result_censored`), and accumulate
sums and moments in exact rationals before a single final binary64 rounding.

| Method | Definition |
| --- | --- |
| `min:v1`, `max:v1` | Finite extremum; retains tie count and up to eight origin IDs. |
| `sample_mean:v1` | Equal-weight arithmetic observation mean (not time-weighted or replicate-averaged). |
| `last:v1` | Observation at maximum native time (`ambiguous` on timestamp ties). |
| `event_value:v1` | Observation matching an event instant (`exact`, `prior`, `next`, or `nearest` within finite tolerance; `ambiguous` on ties). |
| `rate:v1` | Equal-weight OLS slope over native hours (`linear` on `y`, or `log_linear` on `ln y` for positive ratio-scale units; requires `n ≥ 3` across `≥ 2` distinct times). |

- **Rate uncertainty and autocorrelation gate (`rate:v1`):** `Sxx = Σ x² − (Σ x)² / n`,
  `Sxy = Σ xy − (Σ x)(Σ y) / n`, `Syy = Σ y² − (Σ y)² / n`, `slope = Sxy / Sxx`,
  `RSS = Syy − Sxy² / Sxx`, and `SE = sqrt(RSS / (n − 2) / Sxx)`. Because OLS assumes
  independent residuals, `SE` is withheld (`autocorrelated_residuals`) when lag-1 residual
  autocorrelation `r = Σ(e_i e_{i+1}) / Σ(e_i²) > 2 / sqrt(n)`. The 95% confidence
  interval `slope ± t(0.975, n − 2) · SE` is derived on read and covers fit scatter only.
- **GF07 worked example (`sample_mean:v1`):** for readings `(0 h, 0 g/L)`, `(1 h, 10 g/L)`,
  and `(10 h, 10 g/L)`, `sample_mean:v1` equals `(0 + 10 + 10) / 3 = 20/3 ≈ 6.67 g/L`
  (equal weight per sample), whereas linear-interpolation time averaging gives `9.5 g/L`.
  Run `make ci-gf07` to check [`backend/scripts/gf07.py`](../backend/scripts/gf07.py)
  against [`backend/tests/test_scientific_methods.py`](../backend/tests/test_scientific_methods.py).
- **Titer bases and harvest titer:** `concentration` (g/L broth), `cell_content`
  (`g/g × dry_cell_weight`), `mass_fraction` (`wt% × broth_density (kg/L) × 10`), and
  `active_titer` (activity/volume, disjoint from mass units). `harvest_titer` uses
  `event_value:v1` (`prior`) against the unique `final_harvest` event (continuous runs
  refuse).
- **Growth-window suggestion and run comparison:** exponential growth-window detection
  follows [Hall et al. (2014)](https://doi.org/10.1093/molbev/mst187); comparison
  interpolation and summary statistics follow
  [NIST DLMF 3.3.E14](https://dlmf.nist.gov/3.3.E14) and
  [NIST/SEMATECH e-Handbook](https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm)
  ([measures of scale](https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm)).

## Reactor material balances

Open-reactor material balances (`backend/app/services/balance/`) follow section 6.1 of
[Doran, *Bioprocess Engineering Principles*, 2nd ed.](https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles).
Because feeding, evaporation, and sampling change working volume, concentration
differences are not amounts formed or consumed, and ratios of concentration differences
are not yields.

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
  event), and `whole_cycle` (`/ (V_final · (Δt + turnaround_hours))`). Continuous and
  perfusion runs refuse.
- **Specific growth rate on amounts (`growth_rate_on_amounts:v1`):** OLS slope over time
  of `y(t) = ln n(t) + Σ [−ln(1 − v_k / V_before,k)] + ∫ dVs / V`, canceling dilution and
  sampling (`dn/dt = μ n − (n / V) dVs/dt`). Reports a 95% slope interval covering fit
  scatter only; other balance methods withhold propagated intervals.
- **Specific rates and viable-cell integrals:** cumulative biomass exposure
  `E(t) = ∫ c_X(t) V(t) dt` (trapezoid rule over merged biomass/volume clocks).
  `specific_rate:v1` fits the OLS slope of cumulative net species formation against `E(t)`
  ([MacDonald et al., 2022](https://doi.org/10.1080/19420862.2022.2083465));
  `mean_specific_rate:v1` divides total net species change by total `E(t₁)`
  ([Metiner et al., 2026](https://doi.org/10.1007/s00449-026-03370-2)).
  `viable_cell_integrals:v1` reports volume-weighted IVCC (`cells·day`) and concentration
  IVCD (`cells·day/L`).
- **Repeat assay pooling:** hierarchical equal-weight averaging (injections → aliquots →
  samples at identical time) in exact rationals; excessive replicate spread refuses per
  [FDA OOS Guidance (May 2022), sections IV.C.1 and V.B.2](https://www.fda.gov/media/158416/download).
- **Left-censored substrate assays (`< LLOQ`):** evaluated across exact `[0, LLOQ]`
  interval endpoints rather than substituting `0` or `LLOQ/2`, following
  [Helsel, *Statistics for Censored Environmental Data*](https://doi.org/10.1002/9781118162729)
  and [ICH M10](https://ich.org/guidelines/m10/). Joint strict positivity of rate and
  full-window consumption uses fractional-knapsack optimization (Cormen et al.,
  *Introduction to Algorithms*, 3rd ed., §16.2) verified by Lean certificates in
  [`verification/support/JOINT.md`](../verification/support/JOINT.md).
- **Scope exclusions:** stripped volatile products, CO exchange, continuous/perfusion
  liquid effluent, and propagation of measurement uncertainty through balance formulas.

## Elemental and mass closures

- **Elemental closure (`closure:v1`, net-conversion basis):** for carbon, nitrogen, or
  electrons, each counted species contributes
  `net_i = w_i · (end_i + withdrawn_i + removed_i − start_i − delivered_i)`, with
  `formed = Σ max(net_i, 0)`, `consumed = Σ max(−net_i, 0)`, `closure = formed / consumed`,
  and `unaccounted = consumed − formed`. Electron degree of reduction uses
  `γ = 4C + H − 2O − 3N + 5P + 6S − charge` referenced to CO₂, H₂O, NH₃, phosphate, and
  sulfate, adding net O₂ uptake as `4 mol e⁻ / mol O₂` (nitrate-fed runs are outside
  scope). Ratios are withheld (`too_little_consumed_to_judge`) when `consumed < 0.05 · in`
  while keeping the signed deficit.
- **Five-stream boundary:** accounts for start, end, delivered, withdrawn, and gas streams.
  Continuous and perfusion runs return `partial_coverage` (`liquid_outflow`), reflecting
  the unmeasured liquid effluent highlighted by
  [Hakkaart et al. (2020)](https://doi.org/10.1002/bit.27210).
- **Offline arithmetic receipt:** checks exact rational conservation and
  [IEEE 754-2019](https://doi.org/10.1109/IEEESTD.2019.8766229) binary64 rounding at the
  5% publication boundary; see
  [`verification/support/README.md`](../verification/support/README.md#elemental-closure-receipts).
- **Total broth mass closure (`mass_closure:v1`, inventory basis):** follows
  [Doran, *Bioprocess Engineering Principles*, 2nd ed., §6.1](https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles):
  `calculated_end_mass = start_mass + solutions_delivered + net_O₂_uptake − net_CO₂_release − samples − partial_harvests − evaporation`,
  `mass_closure = calculated_end_mass / measured_end_mass`.

## Off-gas exchange, oxygen transfer, and scale

- **Off-gas exchange and RQ (`backend/app/services/balance/kernel/gas.py`):** requires
  explicit inlet/outlet declarations (air composition is never assumed). Dry/wet basis
  conversion uses measured wet-basis water mole fraction `w`: `y_dry = y_wet / (1 − w)`.
  Outlet molar flow `F_out` resolves by `measured`, `inert_ratio`
  (`Σ(F_j z_j) / z_out`), or dry `remainder`, following equations (1)–(3) of
  [Kilikian and Jurkiewicz](https://www.scielo.br/j/bjce/a/hfLW6m7sVJd6xgt4WS794Fh/?lang=en):
  `OUR_vessel = Σ(F_j yO2_j) − F_out yO2_out` and
  `CER_vessel = F_out yCO2_out − Σ(F_j yCO2_j)`. Unit prefixes follow
  [SI Brochure, Table 7](https://doi.org/10.59161/AUEZ1291); pressure uses
  `1 mmHg = 0.133322387415 kPa` per
  [WMO Codes Registry](https://ci.codes.wmo.int/wmdr/unit/mmHg).
- **Volumetric oxygen transfer (`kLa`):** freshwater saturation `C₀` and pressure
  correction `F_P` follow
  [USGS Technical Memorandum 2011.03, Attachment A4](https://water.usgs.gov/water-resources/memos/documents/WQ.2011.03.pdf)
  and [Benson and Krause (1984)](https://doi.org/10.4319/lo.1984.29.3.0620) (extended to
  `2.0 atm`), giving `C*cal = C₀ · F_P · (y_cal / 0.2095) / 31.998` (mmol/L). From the
  quasi-steady oxygen balance `OUR = kLa (C* − C_L)` in
  [Garcia-Ochoa and Gomez (2009), eqs. (4)–(5), (22)–(24)](https://doi.org/10.1016/j.biotechadv.2008.10.006),
  driving fraction `d = y_out (P − u) / [y_cal (P_cal − u)] − DO / 100` (withheld when
  `d < 0.05` or `|dC_L/dt| > 0.05 · OUR`), `kLa = OUR / (d · C*cal)`.
- **OD-to-DCW calibration:** linear run-scoped declaration
  `c_biomass = OD_canonical × g_per_l_per_unit` (broth basis, nonblank provenance note).
  Published literature ranges in `backend/app/db/seeds/od_dry_weight_factors.csv` are
  displayed for context only and never supply an automatic factor.
- **Bioreactor scale descriptors (`N = RPM / 60`, water defaults `ρ = 1,000 kg/m³`, `μ = 0.001 Pa·s` labeled explicitly):**

| Descriptor | Formula | Published basis |
| --- | --- | --- |
| Ungassed power `P` (W) | `Np · ρ · N³ · D⁵` | [Oldshue (1966)](https://doi.org/10.1002/bit.260080103), [Nienow (2006)](https://doi.org/10.1007/s10616-006-9005-8) |
| Power per working volume `P/V` (W/m³) | `P / V` (`V` in m³) | [Oldshue (1966)](https://doi.org/10.1002/bit.260080103) |
| Impeller tip speed `v_tip` (m/s) | `π · N · D` | [Oldshue (1966)](https://doi.org/10.1002/bit.260080103) |
| Volumetric gas flow (`vvm`) | `Q / V` (`Q` in L/min, `V` in L) | [Nienow (2006)](https://doi.org/10.1007/s10616-006-9005-8) |
| Superficial gas velocity `u_s` (m/s) | `Q_vessel / (π · T² / 4)` (`Q_vessel` at `T_vessel`, `1 atm`) | [Garcia-Ochoa and Gomez (2009)](https://doi.org/10.1016/j.biotechadv.2008.10.006) |
| Impeller Reynolds number `Re` | `ρ · N · D² / μ` | [Oldshue (1966)](https://doi.org/10.1002/bit.260080103), [Nienow (2006)](https://doi.org/10.1007/s10616-006-9005-8) |

## Experiment effects and design planning

Statistical modeling (`backend/app/services/effects/`) and DoE planning/sizing
(`backend/app/services/design_planner/`) refuse rather than fabricate estimates when a
design lacks rank, residual degrees of freedom, or required strata.

- **Coding, conditioning, and linear algebra:** central composite designs code factorial
  points to `±1` and axial points to `±α` per Myers, Montgomery, and Anderson-Cook
  (*Response Surface Methodology*, 3rd ed., Ch. 7). Column scaling follows Belsley, Kuh,
  and Welsch (1980; [Wicklin](https://blogs.sas.com/content/iml/2020/01/29/collinearity-diagnostics-centering.html));
  numerical rank and QR preconditioning follow Golub and Van Loan
  ([*Matrix Computations*, 4th ed., Ch. 5](https://www.press.jhu.edu/books/title/10678/matrix-computations))
  with iterative residual refinement ([Björck, 1967](https://doi.org/10.1007/BF01939321)).
  Exact tie/contact/normal-equation checks use fraction-free elimination
  ([Bareiss, 1968](https://doi.org/10.1090/S0025-5718-1968-0226829-0)) and p-adic lifting
  ([Dixon, 1982](https://doi.org/10.1007/BF01459082);
  [Monagan, 2004](https://doi.org/10.1145/1005285.1005321)). Numerical error bounds follow
  [Goldberg (1991)](https://doi.org/10.1145/103162.103163),
  [Higham](https://doi.org/10.1137/1.9780898718027),
  [Horn and Johnson](https://doi.org/10.1017/CBO9781139020411),
  [Moore, Kearfott, and Cloud](https://doi.org/10.1137/1.9780898717716),
  [Stewart (1977)](https://doi.org/10.1137/1019104), and
  [NIST DLMF 4.24.E3](https://dlmf.nist.gov/4.24.E3) /
  [8.17.E20](https://dlmf.nist.gov/8.17.E20)–[E21](https://dlmf.nist.gov/8.17.E21).
- **Inference and model families:**
  - **Type II ANOVA & marginal means:** Type II sums of squares follow
    [Langsrud (2003)](https://doi.org/10.1023/A:1023260610025); equal-grid estimated
    marginal means follow
    [Searle, Speed, and Milliken (1980)](https://doi.org/10.1080/00031305.1980.10483031).
    Censoring follows the order-statistic gate in Helsel (2005).
  - **Saturated two-level screening:** follows
    [Lenth (1989)](https://stat.cmu.edu/technometrics/80-89/VOL-31-04/v3104469.pdf) with
    half-normal plotting positions from
    [Daniel (1959)](https://doi.org/10.1080/00401706.1959.10489866).
  - **Balanced split-plot designs:** follow
    [Jones and Nachtsheim (2009)](https://doi.org/10.1080/00224065.2009.11917790) and
    Montgomery (*Design and Analysis of Experiments*, 8th ed., Ch. 14), with
    [Satterthwaite (1946)](https://pubmed.ncbi.nlm.nih.gov/20287815/) degrees of freedom
    for cross-stratum means.
  - **Multiple comparisons:** control comparisons use
    [Dunnett (1955)](https://doi.org/10.1080/01621459.1955.10501294); optimization without
    control or limits uses Hsu's MCB
    ([Hsu, 1984](https://doi.org/10.1214/aos/1176346732);
    [Edwards and Hsu, 1983](https://doi.org/10.1080/01621459.1983.10477047)); all-pairs
    comparisons use Tukey–Kramer
    ([Kramer, 1956](https://doi.org/10.2307/3001469)). Multivariate-`t` quantiles combine
    exact rank-2 angular integration
    ([Liu et al., 2013](https://doi.org/10.1016/j.csda.2012.06.007)), trivariate
    correlation integration
    ([Plackett, 1954](https://doi.org/10.1093/biomet/41.3-4.351);
    [Borell, 1975](https://doi.org/10.1007/BF02018814);
    [Genz, 2004](https://doi.org/10.1023/B:STCO.0000035304.20635.31)), and scrambled
    Sobol draws ([Edwards and Berry, 1987](https://doi.org/10.2307/2531545)).
  - **Equivalence, surfaces, and confirmations:** TOST equivalence follows
    [Schuirmann (1987)](https://doi.org/10.1007/BF01068419); canonical quadratic analysis
    follows [NIST/SEMATECH Appendix 5D](https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm);
    independent confirmation runs follow
    [NIST confirmation guidance](https://www.itl.nist.gov/div898/handbook/pri/section4/pri46.htm).
- **Design planning, sizing, and calibration:**
  - Catalog layouts (Plackett–Burman, Box–Behnken, face-centered CCD, mirror foldover)
    follow [NIST design catalog](https://www.itl.nist.gov/div898/handbook/pri/section3/pri33.htm)
    ([foldovers](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3381.htm)) and
    [Xiao, Lin, and Bai (2012)](https://doi.org/10.1080/00224065.2012.11917877) for
    definitive screening designs. Efficiency and single-run deletion updates follow
    [Kiefer and Wolfowitz (1960)](https://doi.org/10.4153/CJM-1960-030-4),
    [Elfving (1952)](https://doi.org/10.1214/aoms/1177729442),
    [Cook and Wong (1994)](https://doi.org/10.1080/01621459.1994.10476794), and
    [Sherman–Morrison](https://doi.org/10.1214/aoms/1177729893) (checked in
    [`verification/support/DELETION.md`](../verification/support/DELETION.md)).
  - Run-count sizing and power follow
    [Browne (1995)](https://doi.org/10.1002/sim.4780141709),
    [NIST chi-square variance pivot](https://www.itl.nist.gov/div898/handbook/eda/section3/eda358.htm),
    [NIST replicated designs](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm),
    [Beal (SAS/STAT power)](https://support.sas.com/documentation/onlinedoc/stat/121/power.pdf#page=161),
    and [Schuirmann and Phillips](https://support.sas.com/documentation/cdl/en/statug/68162/HTML/default/statug_power_details74.htm).
  - Selection-coverage calibration follows
    [Morris, White, and Crowther (2019)](https://doi.org/10.1002/sim.8086) and
    [NIST prediction](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd512.htm),
    [Bonferroni](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm), and
    [Wilson](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) intervals.

## Reproducibility and version constants

- Active analysis guarantees and defaults are registered in
  `backend/app/core/analysis_choices.py` (`GET /api/analysis-choices`).
- Scientific results pin SHA-256 digests of explicit version constants, catalog
  definitions, and active pilot plan approvals. Changing a scientific regression baseline
  requires bumping the matching constant (`make ci-scientific-versions`):
  `EVALUATOR_VERSION` (`services/scientific_methods.py`), `RESOLVER_VERSION`
  (`services/retained_execution.py`), `BALANCE_METHODS` versions
  (`services/balance/evaluator/methods.py`), `BALANCE_RESOLVER_VERSION`
  (`services/balance/retained/resolve.py`), or `INDEPENDENT_MODEL_VERSION` /
  `STUDY_MODEL_VERSION` (`services/effects/fit/model.py`).
- Numerical baselines and R cross-checks are pinned in `@pytest.mark.reference` tests
  under `backend/tests/` and `backend/scripts/effects_reference/`.
