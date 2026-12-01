# Closure scoring on a holdout campaign, 2026-12-01

What the carbon and electron closure rows of `docs/analysis-scoring.md` read against the
generator truth's `expected` closure on 180 synthetic runs, and the limits set from them.
The seeds were chosen after the closure rows were written and before they were scored.

Measured at `071565857` on a macOS laptop, in process, with no database. One run:
generating and scoring the corpus took 245 s, and scoring it alone 10 s.

## Corpus

The `alpha_studies` campaign with every run seed raised by 13,570,000, generator revision
`v4-mechanistic-7`, written from `backend/` with:

    campaign = build_campaign("alpha_studies")
    runs = [run.model_copy(update={"seed": run.seed + 13_570_000}) for run in campaign.runs]
    simulate_campaign(campaign.model_copy(update={"runs": runs}), RunRecipe(seed=42), directory)

and scored with `uv run python -m scripts.analysis_scoring.score <directory>`.

## Closure rows

Relative error against the truth's expected closure. `ecoli_glucose_baseline` exports no
off-gas columns, so its closures are refused as `partial_coverage`.

| quantity | model | runs | median | p95 | max |
|---|---|---|---|---|---|
| `carbon_closure` | `bacillus_secreted` | 15 | 3.81% | 5.83% | 5.83% |
| | `cho_fed_batch` | 51 | 9.58% | 14.11% | 15.44% |
| | `ecoli_recombinant` | 44 | 2.98% | 7.01% | 7.59% |
| | `penicillium_penicillin` | 14 | 0.37% | 3.55% | 3.55% |
| | `pichia_methanol` | 20 | 2.24% | 5.11% | 6.67% |
| | `yeast_ethanol` | 29 | 1.57% | 4.54% | 5.71% |
| | ALL | 180 (7 refused) | 3.66% | 14.11% | 15.44% |
| `electron_closure` | `bacillus_secreted` | 15 | 1.58% | 4.59% | 4.59% |
| | `cho_fed_batch` | 51 | 9.62% | 13.18% | 15.47% |
| | `ecoli_recombinant` | 44 | 3.38% | 7.31% | 7.93% |
| | `penicillium_penicillin` | 14 | 0.91% | 4.17% | 4.17% |
| | `pichia_methanol` | 20 | 1.58% | 4.01% | 5.50% |
| | `yeast_ethanol` | 29 | 1.70% | 5.04% | 7.32% |
| | ALL | 180 (7 refused) | 3.52% | 13.18% | 15.47% |

`cho_fed_batch` reads about 10% from its expected closure on both rows. Its product protein
and its amino acids other than glutamine carry carbon and electrons, and their columns
name no species with a formula, so the closure reads them as absent.

Without the `Total Nitrogen (g/L)` column in the spec, the electron row's median moves
from 1.58% to 3.85% for `bacillus_secreted` and from 1.70% to 1.94% for `yeast_ethanol`:
the truth's expected electron closure counts that column, so the spec reads it.

## Limits

`tolerances.json` gives both rows 5% at the median and 18% at p95, the ALL row's p95 of
14.11% with room for a second seed set. The `cho_fed_batch` override is 13% and 20%. Every
judged row passes at these limits.

## Nitrogen

The nitrogen row, scored on this corpus at `c7c9fdc9e` before it left the harness, read
median errors of 20.80% (`bacillus_secreted`), 213.00% (`cho_fed_batch`), 82.66%
(`penicillium_penicillin`) and 6.87% (`yeast_ethanol`). #244 holds it until the columns it
reads cover each model's nitrogen.

## Other rows

Two growth-rate rows breach on this corpus: `growth_rate_chosen_window` for
`penicillium_penicillin` (median 4.34% against 4%) and `growth_rate_on_amounts` for
`bacillus_secreted` (5.17% against 5%). The same corpus scored at `8b9496432`, before the
closure rows, gives the same growth and yield rows; #245 follows them up.
