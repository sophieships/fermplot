# Analysis scoring

One command scores the product's analysis code against generator truth and physical
bounds on a directory of synthetic runs. It calls the analysis modules in process: no
database, no API. The rules it applies are decision 3 of #203.

## Running it

From the repository root:

    make analysis-scoring CORPUS=backend/generated-data/alpha_studies_main

or from `backend/`: `uv run python -m scripts.analysis_scoring.score DIR`.

The corpus is a directory of `*.csv` files, each with the `*.truth.json` that
`scripts/synth_data/generate.py` writes beside it; a file without its pair is an error.
Generate the corpus at `v4-mechanistic-11` or later to score the dry-cell-weight rates
and at `v4-mechanistic-14` or later to score CHO qP.
Generate at `v4-mechanistic-16` or later to score volumetric productivity.
The command prints one row per quantity and organism model, then an `ALL` row per
quantity, with the coverage rows in a second table, then every refused run with its
reason. The script exits 0 when every row passes, 1 on a breach and 2 when it cannot read
the corpus or the tolerance file, naming the file and what it could not read.

## What each row computes

A run's columns are read from the CSV by the groups in its truth's `series_groups`: each
metric on its group's time column, empty cells skipped. Biomass is `Dry Cell Weight
(g/L)`, or `Viable Cell Density (10^6 cells/mL)` in a run without it (the CHO model, whose
truth growth rate is fitted on viable cell density). The balance rows evaluate a version 2
spec through `balance.evaluator.evaluate_balance_spec`. The run facts supply
`Vessel Volume (L)`. The spec uses `Sampled Volume (L)` as `sampled_volume` when the
run has it, `Glucose Delivered (kg)` as the consumed species' delivered grams, and
`max_bracket_gap_hours` 0.5.

| Quantity | Computed by | Compared with | Runs in the row |
| --- | --- | --- | --- |
| `growth_rate_chosen_window` | `suggest_growth` (`services/growth_suggestion.py`), the Analysis tab's suggested growth rate (`contracts/run-data.md`, "Growth rate window"), with every reading `good` | `signatures.mu_max_fit_1_per_h` | every run with that field |
| `growth_rate_truth_window` | `rate:v1` log-linear through `scientific_methods.evaluate`, over `signatures.exponential_window_h` | `mu_max_fit_1_per_h` | runs with both fields |
| `growth_rate_interval_coverage` | the 95% interval `rate_interval` derives for that same result (`contracts/scientific-specifications.md`) | whether it holds `mu_max_fit_1_per_h` | runs with both fields |
| `growth_rate_on_amounts` | `growth_rate_on_amounts:v1` on biomass over the truth window as an `interval` window | `mu_max_fit_1_per_h + D` | runs with both fields |
| `growth_rate_on_amounts_interval_coverage` | the 95% Student t interval of the same least-squares fit (`contracts/scientific-specifications.md`) | whether it holds `mu_max_fit_1_per_h + D` | runs with both fields |
| `net_formation` | `net_formation:v1` on dry cell weight over an `all` window, using Doran's unsteady-state material balance (`contracts/reactor-balance.md`) | `balance.species_ledger.biomass.formed_g − consumed_g` | runs whose biomass ledger is in grams |
| `specific_rate` | `specific_rate:v1` on the window below | equal-weight least-squares slope with an intercept of cumulative net species formation against cumulative biomass exposure at the usable species assays on the shared span | runs with specific-rate truth on a dry-cell-weight basis |
| `mean_specific_rate` | `mean_specific_rate:v1` on the same window | change in net species formation divided by change in biomass exposure between the shared endpoints | same runs as `specific_rate` |
| `cho_qp` | `mean_specific_rate:v1` on product concentration and viable cell density over an `all` window, in pg/cell/day | `balance.cho_qp.mean_qp_pg_per_cell_day` over the shared assay span | CHO fed-batch runs |
| `volumetric_productivity` | `volumetric_productivity:v1` with `final_pre_harvest`, in g/(L·h) | `balance.volumetric_productivity.final_pre_harvest` | runs with nonzero truth on the product assay below |
| `volumetric_productivity_culture_average` | `volumetric_productivity:v1` with `culture_average`, in g/(L·h) | `balance.volumetric_productivity.culture_average` | same cohort as the headline |
| `biomass_yield_on_glucose` | `yield:v1`, dry cell weight formed over glucose consumed, over an `all` window | net biomass formed over net glucose consumed in `balance.species_ledger` (formed minus consumed, in grams) | runs with dry cell weight whose ledger has both pools in grams |
| `ethanol_yield_on_glucose` | `yield:v1`, `Ethanol (g/L)` formed over `Glucose (g/L)` consumed, over an `all` window | `signatures.ethanol_yield_g_per_g` | runs with that field |
| `carbon_closure` | `closure:v1` of carbon over an `all` window, on the scoring spec below | net-conversion closure from the carbon truth terms for the spec's columns | runs with enough carbon consumed and a nonzero reference ratio |
| `electron_closure` | `closure:v1` of electrons over an `all` window | net-conversion closure from the electron truth terms for the spec's columns | runs with enough electrons consumed and a nonzero reference ratio |
| `mass_closure` | `mass_closure:v1` over an `all` window, on the mass spec below | `balance.mass_closure.ratio` | every run whose truth has that field |
| `biomass_yield_ceiling` | the biomass yield | at most `yield_ceiling_g_per_g` of seeded biomass, including ash, on C6H12O6 = 0.8202 g/g | runs with dry cell weight and glucose columns |
| `ethanol_yield_ceiling` | the ethanol yield | at most `yield_ceiling_g_per_g` of C2H6O on C6H12O6 = 0.5114 g/g (glucose to two ethanol and two CO2) | runs with ethanol and glucose columns |

A closure's scoring spec lists one species entry per column that names a species with a
formula: dry cell weight as biomass with the truth's `element_closure.biomass` formula and
ash fraction, and glucose, glycerol, methanol, lactose, acetate, lactate, ethanol,
penicillin, total nitrogen, glutamine and ammonia with their catalogue formulas. A column
in mmol/L is converted to g/L with `mass_from_amount`, and a `… Delivered (kg)` column is
its species' delivered grams. Product, amino acid and viable cell columns name no species
with a formula and are not read. The gas form is the rates form: `OUR (mmol/L*hr)` and
`CER (mmol/L*hr)`, each `as_named` and divided by `Vessel Volume (L)`, since the corpus's
`Airflow (vvm)` resolves to no gas-flow unit. A run without both columns has no gas form,
so its carbon and electron closures are `partial_coverage`.

The closure reference uses the inventory, delivery, sampling and gas terms from
`balance.element_closure.<element>.pools` that the scoring spec reads, including pools
stored under a product alias. Leaving out pools the spec cannot read gives both sides
the same inputs. For each model and the `ALL` row, take the largest observed median and
p95 across the original `alpha_studies` seeds and seed offsets of 5,260,000, 7,310,000,
9,870,000, 16,820,000, 21,430,000, 30,270,000 and 34,130,000, all at generator revision
`v4-mechanistic-10`. Add 25% to each and round up to a half percentage point. A model
with only refused runs inherits the `ALL` limits.
[Matched-reference closure scores](evidence/2026-12-07-closure-scoring-matched-reference.md)

The columns the spec reads miss most of each model's nitrogen, so nitrogen closure
remains unscored (#244).

Mass closure uses the total-mass balance in Doran,
[*Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515).
The scoring run declares `Vessel Weight (kg)` as a tared scale and takes its constant
density from the truth's `mass_closure.density_g_per_l`. It declares `Feed Delivered (kg)`
and `Base Weight (kg)` as weighed solutions, and supplies the truth's `removed_g` as an
evaporation series spanning the scale readings. The spec reads `Sampled Volume (L)`
and the closures' gas rates. A run without both gas rate columns yields
`partial_coverage`. The truth's `ratio` is calculated over measured end mass for a
perfect reading of those columns. The generator weighs broth and each delivered
solution at their respective densities (#246). The limits come from the
[mass closure holdout](evidence/2026-12-02-mass-closure-holdout.md).

A ceiling is the most product a gram of glucose gives when every electron of the
glucose ends in the product (`core/composition.py`, `yield_ceiling_g_per_g`). The biomass
ceiling uses the same generic species seed row as the generator.

The biomass yield's truth is taken from the ledger and not from `truth_metrics.Yxs_net_*`,
which divides by every carbon source of the model; the balance is asked for glucose alone.
The ledger covers the whole simulation and the balance the span between the first and last
shared observation.

Net formation reads the inoculation event from the run's truth metadata. It uses the
opening dry-cell-weight assay and the last assay to measure inventory change, plus the
biomass withdrawn between them. The ledger has the simulator's integrated formation and
consumption for the full run.

Both specific rates use dry cell weight as biomass. The species is glucose in the
`consumption` direction for E. coli, ethanol in the `formation` direction for yeast,
and biomass in the `formation` direction for the other dry-cell-weight models. The
glucose spec reads delivered grams. The consumption direction reverses the sign of net
formation. CHO exports viable cell density, so it has no mass-based rate score.
Relative error requires nonzero truth.

The window is `all` except for Bacillus. Its earliest dry-cell-weight assays can
round to zero, which the product refuses for exposure. The Bacillus interval runs
from the first assay at or after the recorded `feed_start` to the last assay.

`balance.specific_rates.<species>` gives parallel `times_h`, `net_formation_g` and
`biomass_exposure_g_h` arrays. The assay times for the species and biomass include both
endpoints of their overlapping span. Formation comes from clean inventory change minus
delivery plus the species withdrawn at each sample. Exposure integrates the clean
biomass amount over the dense simulation clock, including the change in amount at each
withdrawal. The evaluator estimates those same quantities from the exported assays and
online readings using its [balance rules](contracts/reactor-balance.md#specific-rates).
The limits use the closure calibration rule and seed offsets, with the held-out offset
of 41,890,000. [Specific-rate scores and limits](evidence/2026-12-07-specific-rate-scoring.md).

CHO qP uses the clean product inventory change plus product withdrawn in samples,
divided by the clean amount-based viable cell exposure over the shared assay span.
The exposure uses the dense simulation clock, with each step ending before the sample
draw at that time. The truth records both terms and the span used for the score.
On the two 180-run calibration corpora, each with 51 CHO runs, the median and p95
relative errors were 3.50% and 10.64% at `v4-mechanistic-2` and 3.47% and 10.55% at
`v4-mechanistic-13`. The limits are 4.5% and 13.5%. The clean trajectories reproduce
the original CHO CSVs in both corpora.

Both productivity rows use inoculation to final harvest and the broth basis in the
[reactor balance contract](contracts/reactor-balance.md#volumetric-productivity).
The cohort and assay-to-pool mapping are fixed before calibration.

| Model | Product assay | Clean species ledger pool |
| --- | --- | --- |
| `ecoli_glucose`, `ecoli_glucose_baseline`, `ecoli_recombinant` | `Product Concentration (g/L)` | soluble `product` |
| `bacillus_secreted` | `Product Concentration (g/L)` | `product` |
| `cho_fed_batch` | `Product Concentration (g/L)` | `product` |
| `pichia_methanol` | `Product Concentration (g/L)` | `product` |
| `penicillium_penicillin` | `Penicillin (g/L)` | `product` |
| `yeast_ethanol` | `Ethanol (g/L)` | `ethanol` |

The closing inventory is the clean amount after the last analytical sample and
before the final drain. The reference subtracts the clean amount at the opening assay
or at inoculation for a declared zero, and any product fed after that opening. The
simulated runs have no earlier partial harvests. The headline divides by final
pre-harvest volume times elapsed hours. The culture average adds back analytical
sample mass after the opening and divides by the dense volume integral, ending each
step just before any draw at that time. Each truth records the bounds and terms.

The corpus imports the E. coli and yeast channels as assay results. It imports the
other product channels as series readings, which use the reading tolerance at harvest.
The harness uses an assay result at opening if it falls within the opening tolerance.
Otherwise it declares zero using the model's inoculation rationale. It
supplies the last recorded vessel volume at harvest as the final drain volume and
the sampled-volume counter for analytical withdrawals. The held-out campaign judges
the `ALL` row for each variant. Both `ALL` rows pass. Both CHO rows breach their locked
limits on the holdout and enter cross-corpus recalibration (#609). Replacing the
harvest assay with its clean concentration brings both errors close to zero.
[Productivity scores and limits](evidence/2026-12-09-volumetric-productivity-scoring.md).

The truth growth rate is fitted on concentrations, while growth on amounts fits
`ln n + ∫ dVs/V = ln c + ln V + ∫ dVs/V` (`contracts/reactor-balance.md`). Its truth is
therefore the truth rate plus the mean slope of `ln V + ∫ dVs/V` over the window:

    D = [ ln(V(τ_m) / V(τ_0)) + Σ_{k<m} (Vs(τ_k+1) − Vs(τ_k)) / V(τ_k) ] / (τ_m − τ_0)

where `τ_0 … τ_m` are the `Vessel Volume (L)` readings inside the truth window and `Vs`
is `Sampled Volume (L)` interpolated linearly onto them. Sampling cancels, since `V`
falls by what `Vs` gains, so `D` is the dilution by feed, base and evaporation over the
window.

On the 180-run `alpha_studies` campaign at generator revision `v4-mechanistic-10`,
net formation scored 3.51% median error and 8.92% at p95. The same campaign with every
seed raised by 7,310,000 scored 3.51% and 9.44%. The limits are 5% and 12%.
The growth-on-amounts intervals covered 167 and 169 of 180 runs, respectively,
within the 90% to 98% band from #203.

## Pass, fail and refusals

A relative-error row scores `|value − truth| / |truth|` per run. `n` counts the row's
runs and `refused` those that got no value: the product's refusal code,
`non_finite_value` for a value that is not a finite number, or
`no_volume_readings_in_window` when `D` has fewer than two volume readings.

The median and p95 are nearest-rank over all `n` runs: the smallest error with at least
half, or 95%, of the runs at or below it. A refused run ranks above every measured error,
so **a refused run never passes**: p95 within its limit means at least 95% of the row's
runs gave a value within it, and a row with more than 5% of its runs refused fails, its
p95 cell reading `refused`. `max` is the largest measured error and is not judged.

A statistic is judged only on a row with enough runs for it to mean something: below 20
runs the p95 is the largest error, and the median of a handful of runs moves with one of
them. The tolerance file's `minimum_runs` sets both sizes. A row passes when every
statistic it is judged on is within its limit; its limit column shows `-` for a statistic
that is not judged, and a row judged on neither reads `too few runs` and does not fail.
Its runs still count in the `ALL` row.

A bound row shows the measured values, not errors. It passes when it measured at least
one run and no value is above the bound. A refused run is not above the bound; it is
counted here and judged by the relative-error row of the same value.

A coverage row counts the runs whose interval holds the truth, bounds included, and
shows them as a share of the runs with an interval. A run without one is refused with the
product's reason: `autocorrelated_residuals` when the standard error is withheld, or the
rate's own code when there is no rate. The `ALL` row passes when the covered runs are at
least the band's `minimum` share of all its runs and at most its `maximum` share of the
runs with an interval. So an interval the product withholds counts against the minimum,
and intervals wider than a 95% interval should be breach the maximum. The row is judged
once it has `minimum_runs.p95` runs, since the band, like the p95, turns on the one run in
twenty outside it; below that it reads `too few runs` and does not fail. A model's row is
shown with the result `-`, and
is neither judged nor counted as having too few runs: the band is set for the quantity
(#203, decision 2), and rows of exactly calibrated intervals fall inside it on 57% of
20-run rows and 69% of 51-run rows, against 98% at 180 runs.

## Tolerance file

`backend/scripts/analysis_scoring/tolerances.json` gives each relative-error quantity a
`median` and a `p95` limit. They apply to every model's row and to the `ALL` row. An
override replaces both limits for one model's row, never the `ALL` row, and needs a
reason. The default limits can also carry a `reason`. A coverage quantity has a
`minimum` and a `maximum` share instead, with no
overrides. `minimum_runs` is the fewest runs a row needs for each statistic to be judged:

    "minimum_runs": {"median": 10, "p95": 20},
    "growth_rate_on_amounts": {
      "median": 0.04,
      "p95": 0.12,
      "overrides": {"cho_fed_batch": {"median": 0.05, "p95": 0.15, "reason": "..."}}
    },
    "growth_rate_interval_coverage": {"minimum": 0.90, "maximum": 0.98}

The harness refuses a file that misses `minimum_runs` or a quantity, names an unknown
quantity or key, has a limit that is not a positive number, or has a band that is not
two shares in (0, 1] with its minimum at or below its maximum.

Whoever judges a lane owns this file, the truth fields and the holdout seeds; a lane the
harness scores edits none of them. Limits only tighten, and a pull request that loosens
one says which and why in its body.

## Tests

`backend/tests/test_synth_analysis_scoring.py` (marker `synth`, `make test-synth`)
generates the `company_history_preview` campaign with every seed raised by 9,120,000, so
it shares no seed with a corpus and scores it. Its twelve runs can judge pooled
medians and bounds. All ten eligible runs must give both specific rates. The test
excepts the fitted pooled median because the accuracy limit uses the model mix of the
larger `alpha_studies` corpora. It checks the mean against its pooled median limit.
Each interval must be centred on that run's truth-window rate and each coverage refusal
must carry the product's reason.
`backend/tests/test_analysis_scoring.py` covers the scoring arithmetic on hand-made
results, and the coverage quantity on hand-made runs. The pull-request gate runs both,
over the selection cap or not, when a diff changes `scripts/analysis_scoring/`, an `app`
module that package imports directly, or a service one of those modules imports
(`analysis_scoring_tests` in `scripts/test_sets.py`);
other `synth` tests run there only when the generator or a `synth` test changes.

## Adding a quantity

Add one function in `scripts/analysis_scoring/` that returns `Measured`,
`Refused`, or `None` for a run with nothing to score, list it in `quantities.QUANTITIES`, and give it
limits in `tolerances.json`; a bound sets `ceiling` instead and has no limits. A coverage
quantity sets `coverage`, returns `Interval`, and has a band.
