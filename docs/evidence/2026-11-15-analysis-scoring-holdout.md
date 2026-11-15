# Analysis scoring on a holdout campaign, 2026-11-15

What the analysis code reads against generator truth on 180 synthetic runs that no
change to the analysis was developed on: the Analysis tab's growth rate
(`contracts/run-data.md`, "Growth rate window"), `rate:v1` over the generator's own
exponential window, and the reactor balance's growth rate on amounts and ethanol yield
(`contracts/reactor-balance.md`). `docs/analysis-scoring.md` defines each row.

Measured at `78355ee81` (branch `feat/2066-scoring-harness`: main at `e38f580fa` plus the
growth-window change of #2071 and the harness) on Sophie's laptop (macOS), in process,
with no database.

## Corpus

The `alpha_studies` campaign with every run seed raised by 7,310,000, generator revision
`v4-mechanistic-5`, written from `backend/` with:

    campaign = build_campaign("alpha_studies")
    runs = [run.model_copy(update={"seed": run.seed + 7_310_000}) for run in campaign.runs]
    simulate_campaign(campaign.model_copy(update={"runs": runs}), RunRecipe(seed=42), directory)

(`scripts.synth_data.campaign_factory`, `.models`, `.simulator`). The seeds were chosen
after the growth-window rule and the balance module were written and before either was
scored on them.

## Result

`make analysis-scoring CORPUS=<directory>`, exit status 0. Errors are relative to truth;
a bound row shows values in g/g.

```text
quantity                   model                     n  refused  median     p95     max  limit          result
growth_rate_chosen_window  bacillus_secreted        15        0   4.17%   9.31%   9.31%  5% / -         pass
growth_rate_chosen_window  cho_fed_batch            51        0   2.50%  10.30%  13.36%  4% / 12%       pass
growth_rate_chosen_window  ecoli_glucose_baseline    7        0   2.39%   8.80%   8.80%  - / -          too few runs
growth_rate_chosen_window  ecoli_recombinant        44        0   2.82%   8.69%  13.41%  4% / 12%       pass
growth_rate_chosen_window  penicillium_penicillin   14        0   3.53%   9.77%   9.77%  4% / -         pass
growth_rate_chosen_window  pichia_methanol          20        0   1.74%   4.56%   5.63%  4% / 12%       pass
growth_rate_chosen_window  yeast_ethanol            29        0   3.79%  29.58%  31.26%  6% / 32%       pass
growth_rate_chosen_window  ALL                     180        0   2.73%  10.30%  31.26%  4% / 12%       pass
growth_rate_truth_window   bacillus_secreted        15        0   4.16%  10.19%  10.19%  5% / -         pass
growth_rate_truth_window   cho_fed_batch            51        0   2.41%  11.24%  15.35%  4% / 12%       pass
growth_rate_truth_window   ecoli_glucose_baseline    7        0   1.87%   3.87%   3.87%  - / -          too few runs
growth_rate_truth_window   ecoli_recombinant        44        0   1.91%   8.69%  13.41%  4% / 12%       pass
growth_rate_truth_window   penicillium_penicillin   14        0   3.74%   9.61%   9.61%  4% / -         pass
growth_rate_truth_window   pichia_methanol          20        0   1.68%   5.04%   6.37%  4% / 12%       pass
growth_rate_truth_window   yeast_ethanol            29        0   3.48%  13.80%  16.97%  4% / 22%       pass
growth_rate_truth_window   ALL                     180        0   2.57%   9.61%  16.97%  4% / 12%       pass
growth_rate_on_amounts     bacillus_secreted        15        0   4.24%  10.43%  10.43%  5% / -         pass
growth_rate_on_amounts     cho_fed_batch            51        0   2.30%   8.96%  15.00%  4% / 12%       pass
growth_rate_on_amounts     ecoli_glucose_baseline    7        0   1.86%   3.80%   3.80%  - / -          too few runs
growth_rate_on_amounts     ecoli_recombinant        44        0   1.93%   8.69%  13.38%  4% / 12%       pass
growth_rate_on_amounts     penicillium_penicillin   14        0   3.71%   9.70%   9.70%  4% / -         pass
growth_rate_on_amounts     pichia_methanol          20        0   1.78%   5.07%   6.36%  4% / 12%       pass
growth_rate_on_amounts     yeast_ethanol            29        0   3.44%  13.74%  16.49%  4% / 22%       pass
growth_rate_on_amounts     ALL                     180        0   2.54%   9.06%  16.49%  4% / 12%       pass
ethanol_yield_on_glucose   yeast_ethanol            29        0   4.09%   7.93%  10.52%  5% / 12%       pass
ethanol_yield_on_glucose   ALL                      29        0   4.09%   7.93%  10.52%  5% / 12%       pass
ethanol_yield_ceiling      yeast_ethanol            29        0  0.4014  0.4549  0.4570  max <= 0.5114  pass
ethanol_yield_ceiling      ALL                      29        0  0.4014  0.4549  0.4570  max <= 0.5114  pass

all 25 judged rows pass; 3 rows have too few runs to judge
```

## Reading it

- The reference estimator, `rate:v1` over the truth window, is itself 2.6% from truth at
  the median and 9.6% at p95. The growth truth is a fit on the same noisy observations
  the estimators read, so these rows measure agreement with that fit, not with the
  simulated organism's rate constant.
- The product's chosen window costs 0.2 points of median error over the truth window on
  all runs. The exception is yeast, where the chosen window can extend past the glucose
  phase: p95 29.6% against 13.8% on the truth window.
- Growth on amounts agrees with growth on concentrations plus the window's dilution to
  within the scatter of either.
- Every ethanol yield is under the stoichiometric ceiling of 0.5114 g/g, the largest
  0.4570 g/g.
- Bacillus medians sit at 4.2% on all three growth rows, the reference estimator
  included: dry cell weight is recorded to 0.01 g/L and its windows start near 0.1 g/L.

## Not measured

Biomass yield (the generator did not yet publish formed and consumed amounts), interval
coverage, real fermentation files, and any model with fewer than ten runs in the
campaign for its median or twenty for its p95.
