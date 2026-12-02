# Mass closure scoring on a holdout campaign, 2026-12-02

What the `mass_closure` row of `docs/analysis-scoring.md` reads against the generator
truth's `mass_closure.ratio` on 180 synthetic runs, and the limits set from them. The seeds
were chosen after the row was written and before it was scored, and no earlier corpus used
them.

Measured at `481ae4c10` on a macOS laptop (Apple M2 Max), in process, with no database.
One run: generating the corpus took 242 s, and scoring it 14 s.

## Corpus

The `alpha_studies` campaign with every run seed raised by 21,460,000, generator revision
`v4-mechanistic-7`, written from `backend/` with:

    campaign = build_campaign("alpha_studies")
    runs = [run.model_copy(update={"seed": run.seed + 21_460_000}) for run in campaign.runs]
    simulate_campaign(campaign.model_copy(update={"runs": runs}), RunRecipe(seed=42), directory)

and scored with `uv run python -m scripts.analysis_scoring.score <directory>`.

The truth's expected ratio ranges from 0.9617 to 1.0251, median 1.0056, over the 180 runs.

## Mass closure row

Relative error against the truth's ratio. `ecoli_glucose_baseline` exports no off-gas
columns, so its mass closures are refused as `partial_coverage`.

| model | runs | median | p95 | max |
|---|---|---|---|---|
| `bacillus_secreted` | 15 | 0.06% | 0.16% | 0.16% |
| `cho_fed_batch` | 51 | 0.03% | 0.08% | 0.13% |
| `ecoli_recombinant` | 44 | 0.04% | 0.11% | 0.12% |
| `penicillium_penicillin` | 14 | 0.07% | 0.32% | 0.32% |
| `pichia_methanol` | 20 | 0.07% | 0.22% | 0.29% |
| `yeast_ethanol` | 29 | 0.03% | 0.10% | 0.11% |
| ALL | 180 (7 refused) | 0.04% | 0.22% | 0.32% |

## Limits

`tolerances.json` gives the row 0.2% at the median and 0.5% at p95: the ALL row's p95 of
0.22% with room for a second seed set. Every judged row passes at these limits.

## Other rows

Seven growth-rate rows breach on this corpus: `growth_rate_chosen_window` for
`ecoli_recombinant`, and `growth_rate_truth_window` and `growth_rate_on_amounts` for
`bacillus_secreted`, `pichia_methanol` and `yeast_ethanol`. The same corpus scored on main
at `520b92ad4` gives the same seven breaches and identical values on every row other than
`mass_closure`; #245 follows the growth rows up.
