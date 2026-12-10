# Analysis scoring

The command scores the product's analysis code against generator truth and physical
bounds for a directory of synthetic runs. It calls the analysis modules in process
without a database or API. See decision 3 of #203 for the rules.

## Running it

From the repository root:

    make analysis-scoring CORPUS=backend/generated-data/alpha_studies_main

or from `backend/`: `uv run python -m scripts.analysis_scoring.score DIR`.

The corpus is a directory of `*.csv` files. `scripts/synth_data/generate.py` writes a
`*.truth.json` beside each CSV file. A file without its pair is an error.
Generate the corpus at `v4-mechanistic-11` or later to score the dry-cell-weight rates
and at `v4-mechanistic-14` or later to score CHO qP.
Generate at `v4-mechanistic-16` or later to score volumetric productivity.

The command prints one row per quantity and organism model, then an `ALL` row per
quantity. It prints coverage rows in a second table, then each refused run with its
reason. It exits 0 if every row passes and 1 on a breach. It exits 2 if it cannot read
the corpus or tolerance file. It names the file and what it could not read.

## What each row computes

The run's truth file maps CSV columns in `series_groups`.
The harness reads each metric against its group's time column and skips empty cells.
Biomass is `Dry Cell Weight
(g/L)`, or `Viable Cell Density (10^6 cells/mL)` in a run without dry cell weight. The
CHO model fits its truth growth rate on viable cell density.

The balance rows evaluate a version 2 spec through `balance.evaluator.evaluate_balance_spec`.
Run facts supply `Vessel Volume (L)`. The spec uses `Sampled Volume (L)` as `sampled_volume` when the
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

A closure spec lists one entry per column that names a species with a formula. Dry cell
weight represents biomass, with formula and ash fraction from `element_closure.biomass` in
the truth file. The spec uses catalog formulas for glucose, glycerol,
methanol, lactose, acetate, lactate, ethanol, penicillin, total nitrogen, glutamine, and
ammonia. The harness converts columns from mmol/L to g/L with `mass_from_amount`.
A `… Delivered (kg)` column gives delivered grams for its species. The harness skips
product, amino acid, and viable cell columns because they name no species with a formula.

The gas form uses rates because `Airflow (vvm)` in the corpus resolves to no gas-flow unit.
It reads `OUR (mmol/L*hr)` and `CER (mmol/L*hr)`, each `as_named` and divided by
`Vessel Volume (L)`. A run without both rate columns has no gas form. Its carbon and
electron closures are `partial_coverage`.

The closure reference uses the inventory, delivery, sampling and gas terms from
`balance.element_closure.<element>.pools` that the scoring spec reads, including pools
stored under a product alias. Leaving out pools the spec cannot read gives both sides
the same inputs.

Calibrate on the original `alpha_studies` seeds and their offsets. Use offsets of
5,260,000, 7,310,000, 9,870,000, 16,820,000, 21,430,000, 30,270,000, and 34,130,000.
Use generator revision `v4-mechanistic-10` for all seeds.

For each model and the `ALL` row, take the largest observed median and p95 across those
seeds. Add 25% to each and
round up to a half percentage point. A model with only refused runs inherits the `ALL` limits.
[Matched-reference closure scores](evidence/2026-12-07-closure-scoring-matched-reference.md)

The spec misses most of each model's nitrogen, so the harness skips nitrogen closure (#244).

Mass closure uses the total-mass balance in Doran,
[*Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515).
The scoring run declares `Vessel Weight (kg)` as a tared scale and takes its constant
density from the truth's `mass_closure.density_g_per_l`. It declares `Feed Delivered (kg)`
and `Base Weight (kg)` as weighed solutions. It supplies the truth's `removed_g` as an
evaporation series that spans the scale readings.

The spec reads `Sampled Volume (L)` and the closures' gas rates. A run without both gas
rate columns yields `partial_coverage`.

With a perfect reading of those columns, the truth's `ratio` divides by measured end
mass. The generator weighs broth and each delivered solution at their respective densities
(#246). The limits come from the
[mass closure holdout](evidence/2026-12-02-mass-closure-holdout.md).

A ceiling is the most product a gram of glucose gives when every electron of the
glucose ends in the product (`core/composition.py`, `yield_ceiling_g_per_g`). The biomass
ceiling uses the same generic species seed row as the generator.

The harness takes biomass yield truth from `balance.species_ledger` and asks the balance for
glucose alone. `truth_metrics.Yxs_net_*` divides by every carbon source of the model.
`balance.species_ledger` covers the whole simulation. The balance spans the first and last
shared observations.

Net formation reads the inoculation event from the run's truth metadata. It uses the
opening and last dry-cell-weight assays for inventory change, plus the biomass that
samples withdraw between them. `balance.species_ledger` holds integrated formation and consumption
from the simulator for the full run.

Both specific rates use dry cell weight as biomass. For E. coli, the species is glucose
in the `consumption` direction. For yeast, it is ethanol in the `formation` direction.
For the other dry-cell-weight models, it is biomass in the `formation` direction.
The glucose spec reads delivered grams. The consumption direction reverses the sign of
net formation.

CHO exports viable cell density, so it has no mass-based rate score.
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
online readings using its [balance rules](contracts/reactor-balance.md#balance-quantities).

The limits use the closure calibration rule and seed offsets, with the held-out offset
of 41,890,000. [Specific-rate scores and limits](evidence/2026-12-07-specific-rate-scoring.md).

For CHO qP, add the clean product inventory change to the product that samples withdraw.
Divide that sum by the clean amount-based viable cell exposure over the shared assay span.
The exposure uses the dense simulation clock, with each step ending before the sample
draw at that time. The truth records both terms and the span used for the score.

Each of the two 180-run calibration corpora contains 51 CHO runs. The median and p95
relative errors were 3.50% and 10.64% at `v4-mechanistic-2`. They were 3.47% and 10.55% at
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
pre-harvest volume times elapsed hours.

The culture average adds back analytical sample mass after the opening. It divides by
the dense volume integral. Each step ends just before any draw at that time, and each
truth records the bounds and terms.

The corpus imports the E. coli and yeast channels as assay results. It imports the
other product channels as series readings, which use the reading tolerance at harvest.
The harness uses an assay result at opening if it falls within the opening tolerance.
Otherwise it declares zero using the model's inoculation rationale. It
supplies the last recorded vessel volume at harvest as the final drain volume and
the sampled-volume counter for analytical withdrawals.

The held-out campaign judges the `ALL` row for each variant. Both `ALL` rows pass.
Both CHO rows breach their locked
limits on the holdout and enter cross-corpus recalibration (#609). Replacing the
harvest assay with its clean concentration brings both errors close to zero.
[Productivity scores and limits](evidence/2026-12-09-volumetric-productivity-scoring.md).

The truth calculation fits the growth rate on concentrations. Growth on amounts fits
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
runs. `refused` counts runs that got no value. The harness reports the product's refusal
code, `non_finite_value` for a value that is not finite, or `no_volume_readings_in_window`
when `D` has fewer than two volume readings.

The median and p95 use the nearest-rank method over all `n` runs. Each gives the smallest
error at or below which at least half, or 95%, of the runs fall, respectively. A refused
run ranks above every measured error, so **a refused run never passes**. A p95 within
its limit means at least 95% of the row's runs gave a value within that limit. A row
with more than 5% refused runs fails and shows `refused` in its p95 cell.

`max` shows the largest measured error without a judgment.

The harness judges a statistic only when the row has enough runs. Below 20 runs, the
p95 is the largest error. With few runs, the median moves with a change to one run.
The tolerance file's `minimum_runs` sets both minimum sizes.

A row passes if every judged statistic meets its limit. The limit column shows `-` for
each skipped statistic. If the harness skips both, the row reads `too few runs` and
does not fail. Its runs still count in the `ALL` row.

A bound row shows the measured values, not errors. It passes when it measured at least
one run and no value is above the bound. A refused run is not above the bound. The
bound row counts refusals. The relative-error row for the same value judges them.

A coverage row counts the runs whose interval holds the truth, including at either bound.
It shows them as a share of the runs with an interval. The harness refuses a run without
an interval and gives the product's reason. It reports `autocorrelated_residuals` when
the product withholds the standard error, or the rate's own code when there is no rate.

The `ALL` row passes if coverage meets both limits. Coverage is at least the band's
`minimum` share of all runs and at most its `maximum` share of runs with an interval.
Withheld intervals count against the minimum. The maximum flags intervals wider than a
95% interval should be.

The harness judges the row once it has `minimum_runs.p95` runs. Like the p95, the band
depends on the one run in twenty outside it. Below that run count, the row reads
`too few runs` and does not fail.

A model's row shows `-`. The harness neither judges it nor counts it as having too few
runs. The band applies to the quantity (#203, decision 2). With exactly calibrated
intervals, 57% of 20-run rows and 69% of 51-run rows fall inside the band. At 180 runs,
98% of rows fall inside the band.

## Tolerance file

`backend/scripts/analysis_scoring/tolerances.json` gives each relative-error quantity a
`median` and a `p95` limit. They apply to every model's row and to the `ALL` row. An
override replaces both limits for one model's row, never the `ALL` row, and needs a
reason. The default limits can also carry a `reason`. A coverage quantity has a
`minimum` and a `maximum` share instead, with no
overrides. `minimum_runs` gives the fewest runs a row needs before the harness judges
each statistic.

    "minimum_runs": {"median": 10, "p95": 20},
    "growth_rate_on_amounts": {
      "median": 0.04,
      "p95": 0.12,
      "overrides": {"cho_fed_batch": {"median": 0.05, "p95": 0.15, "reason": "..."}}
    },
    "growth_rate_interval_coverage": {"minimum": 0.90, "maximum": 0.98}

The harness refuses a file that lacks `minimum_runs` or a quantity. It also refuses a
file with an unknown quantity or key, or a limit that is not a positive number. For a
band, it requires two shares in (0, 1] and a minimum at or below the maximum.

Whoever judges a lane owns this file, the truth fields and the holdout seeds; a lane the
harness scores edits none of them. Limits only tighten, and a pull request that loosens
one says which and why in its body.

## Tests

`backend/tests/test_synth_analysis_scoring.py` (marker `synth`, `make test-synth`)
generates the `company_history_preview` campaign. It raises every seed by 9,120,000,
so the campaign shares no seed with a corpus. The test scores the campaign.

Its twelve runs can judge pooled medians and bounds. All ten eligible runs must give both specific rates. The test
excepts the fitted pooled median because the accuracy limit uses the model mix of the
larger `alpha_studies` corpora. It checks the mean against its pooled median limit.

Each interval must have that run's truth-window rate at its center. Each coverage
refusal must carry the product's reason.

`backend/tests/test_analysis_scoring.py` checks scoring arithmetic on hand-made results
and coverage on hand-made runs. The pull request gate runs both tests regardless of the
selection cap when a diff changes `scripts/analysis_scoring/`. It also runs them for a
change to an `app` module that package imports directly or a service that module imports
(`analysis_scoring_tests` in `scripts/test_sets.py`). Other `synth` tests run there only
when the generator or a `synth` test changes.

## Adding a quantity

Add one function in `scripts/analysis_scoring/` that returns `Measured`, `Refused`,
or `None` for a run with nothing to score. List it in `quantities.QUANTITIES`.
Give it limits in `tolerances.json`. A bound sets `ceiling` and has no limits.
A coverage quantity sets `coverage`, returns `Interval`, and has a band.
