# Specific-rate scoring, 2026-12-07

Both rates use the shared span of species and dry-cell-weight assays. The fitted rate
uses the species assays on that span. The mean uses its endpoints. The generator
truth comes from clean formation and in-vessel biomass exposure.
[Analysis scoring](../analysis-scoring.md).

## Corpora

Each corpus is a 180-run `alpha_studies` campaign at generator revision
`v4-mechanistic-11`. The calibration offsets are 0, 5,260,000, 7,310,000, 9,870,000,
16,820,000, 21,430,000, 30,270,000 and 34,130,000. The held-out offset is 41,890,000.
The original campaign uses offset 0. Generate the others by adding the offset to each
run's seed before calling `simulate_campaign` with `RunRecipe(seed=42)`.
All 1,620 CSV checksums match the same seeds at `v4-mechanistic-10`.

Each corpus has 129 runs with dry cell weight. The 51 CHO runs report viable cell
density, so they do not enter either rate row. The minimum is 10 runs to judge a median
and 20 to judge p95. The tables show all observed statistics, including those for rows
with too few runs to judge.

## Calibration scores

Each score cell gives the median, p95 and maximum relative error in that order.
The Bacillus window starts at the first assay at or after the recorded feed start.
On offset 9,870,000, the whole-run spec refused 13 of 15 Bacillus runs because
early dry-cell-weight assays were zero. The fed interval uses a declared event and
gives a rate for all 15 runs.

### Fitted specific rate

| Model | Runs | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 4.57% / 30.44% / 30.44% | 5.39% / 24.09% / 24.09% | 8.61% / 34.43% / 34.43% | 4.42% / 23.36% / 23.36% | 4.59% / 12.16% / 12.16% | 8.08% / 30.35% / 30.35% | 12.62% / 40.10% / 40.10% | 5.97% / 14.57% / 14.57% |
| `ecoli_glucose_baseline` | 7 | 1.03% / 4.08% / 4.08% | 1.94% / 3.27% / 3.27% | 0.45% / 1.90% / 1.90% | 1.04% / 2.81% / 2.81% | 0.78% / 1.90% / 1.90% | 0.66% / 2.51% / 2.51% | 0.61% / 1.94% / 1.94% | 0.49% / 1.41% / 1.41% |
| `ecoli_recombinant` | 44 | 0.90% / 2.36% / 3.53% | 0.90% / 2.34% / 3.48% | 0.99% / 2.33% / 2.70% | 0.75% / 2.43% / 3.62% | 0.91% / 2.43% / 4.65% | 1.01% / 3.16% / 4.01% | 0.90% / 2.15% / 2.51% | 1.29% / 2.99% / 4.20% |
| `penicillium_penicillin` | 14 | 1.21% / 6.16% / 6.16% | 2.00% / 4.01% / 4.01% | 1.72% / 5.00% / 5.00% | 1.32% / 3.97% / 3.97% | 1.75% / 4.27% / 4.27% | 2.84% / 7.13% / 7.13% | 1.05% / 3.94% / 3.94% | 1.24% / 6.00% / 6.00% |
| `pichia_methanol` | 20 | 1.58% / 3.46% / 4.60% | 1.66% / 3.50% / 3.56% | 1.46% / 3.83% / 4.53% | 1.44% / 3.90% / 4.07% | 1.18% / 2.97% / 3.17% | 1.48% / 4.08% / 5.59% | 1.54% / 2.47% / 3.46% | 1.36% / 2.56% / 2.90% |
| `yeast_ethanol` | 29 | 1.42% / 3.94% / 4.96% | 1.64% / 3.86% / 4.14% | 1.95% / 3.87% / 4.20% | 1.04% / 3.93% / 5.28% | 1.21% / 3.90% / 4.21% | 1.80% / 4.16% / 4.23% | 1.47% / 6.21% / 7.26% | 1.36% / 5.43% / 6.30% |
| ALL | 129 | 1.41% / 6.16% / 30.44% | 1.56% / 6.95% / 24.09% | 1.48% / 9.28% / 34.43% | 1.09% / 6.37% / 23.36% | 1.19% / 4.87% / 12.16% | 1.56% / 8.19% / 30.35% | 1.35% / 15.31% / 40.10% | 1.36% / 6.45% / 14.57% |

### Mean specific rate

| Model | Runs | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 7.84% / 24.41% / 24.41% | 4.96% / 13.89% / 13.89% | 6.41% / 22.46% / 22.46% | 5.91% / 15.23% / 15.23% | 4.12% / 11.20% / 11.20% | 9.47% / 24.18% / 24.18% | 3.50% / 9.57% / 9.57% | 6.25% / 19.59% / 19.59% |
| `ecoli_glucose_baseline` | 7 | 1.93% / 4.69% / 4.69% | 2.25% / 3.57% / 3.57% | 0.51% / 2.21% / 2.21% | 1.06% / 2.21% / 2.21% | 0.63% / 1.85% / 1.85% | 1.74% / 2.56% / 2.56% | 1.59% / 2.97% / 2.97% | 0.80% / 1.95% / 1.95% |
| `ecoli_recombinant` | 44 | 1.19% / 2.43% / 2.51% | 0.82% / 2.37% / 2.89% | 0.88% / 2.50% / 3.10% | 0.63% / 2.42% / 2.75% | 0.94% / 2.36% / 4.65% | 0.75% / 2.57% / 3.94% | 0.61% / 2.47% / 2.58% | 1.25% / 2.91% / 3.66% |
| `penicillium_penicillin` | 14 | 1.82% / 8.17% / 8.17% | 1.80% / 8.57% / 8.57% | 4.34% / 12.56% / 12.56% | 3.67% / 7.79% / 7.79% | 2.58% / 10.76% / 10.76% | 4.00% / 9.40% / 9.40% | 3.02% / 12.10% / 12.10% | 2.88% / 10.89% / 10.89% |
| `pichia_methanol` | 20 | 3.33% / 7.45% / 8.02% | 2.24% / 5.20% / 5.36% | 2.72% / 10.15% / 15.99% | 2.22% / 6.09% / 8.56% | 2.62% / 7.18% / 11.30% | 3.16% / 6.91% / 8.46% | 2.95% / 8.40% / 8.69% | 1.72% / 5.84% / 10.75% |
| `yeast_ethanol` | 29 | 2.74% / 8.61% / 9.87% | 2.67% / 5.86% / 9.28% | 3.73% / 10.70% / 11.06% | 2.86% / 7.89% / 8.56% | 2.15% / 5.88% / 6.32% | 2.23% / 7.06% / 7.29% | 1.84% / 11.25% / 12.75% | 4.33% / 7.75% / 10.48% |
| ALL | 129 | 1.80% / 9.87% / 24.41% | 1.93% / 6.98% / 13.89% | 1.83% / 10.70% / 22.46% | 1.73% / 8.56% / 15.23% | 1.65% / 7.51% / 11.30% | 2.00% / 10.01% / 24.18% | 1.80% / 9.34% / 12.75% | 1.80% / 8.96% / 19.59% |

## Limits

For each statistic and model, take the largest value across the eight calibration
corpora. Add 25% and round up to the next half percentage point. The `ALL` limits use
the same calculation on the pooled statistics. All 12 judged specific-rate rows
pass on each calibration corpus. The two baseline E. coli rows have too few runs.
There were no refusals for either rate on the calibration corpora.

| Model | Fitted calibration maxima | Fitted limits | Mean calibration maxima | Mean limits |
| --- | --- | --- | --- | --- |
| `bacillus_secreted` | 12.62% / 40.10% | 16% / 50.5% | 9.47% / 24.41% | 12% / 31% |
| `ecoli_glucose_baseline` | 1.94% / 4.08% | 2.5% / 5.5% | 2.25% / 4.69% | 3% / 6% |
| `ecoli_recombinant` | 1.29% / 3.16% | 2% / 4% | 1.25% / 2.91% | 2% / 4% |
| `penicillium_penicillin` | 2.84% / 7.13% | 4% / 9% | 4.34% / 12.56% | 5.5% / 16% |
| `pichia_methanol` | 1.66% / 4.08% | 2.5% / 5.5% | 3.33% / 10.15% | 4.5% / 13% |
| `yeast_ethanol` | 1.95% / 6.21% | 2.5% / 8% | 4.33% / 11.25% | 5.5% / 14.5% |
| ALL | 1.56% / 15.31% | 2% / 19.5% | 2.00% / 10.70% | 2.5% / 13.5% |

## Held-out check

The 41,890,000 offset was scored after the limits were set. All 12 judged
specific-rate rows passed, with zero refusals across 129 runs for each rate.

| Model | Runs | Fitted median / p95 / max | Mean median / p95 / max |
| --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 6.79% / 17.28% / 17.28% | 3.52% / 17.57% / 17.57% |
| `ecoli_glucose_baseline` | 7 | 0.37% / 0.92% / 0.92% | 0.47% / 1.57% / 1.57% |
| `ecoli_recombinant` | 44 | 0.85% / 2.16% / 3.49% | 0.82% / 2.38% / 3.20% |
| `penicillium_penicillin` | 14 | 1.65% / 4.42% / 4.42% | 2.57% / 7.10% / 7.10% |
| `pichia_methanol` | 20 | 1.37% / 3.87% / 5.08% | 3.07% / 8.96% / 10.86% |
| `yeast_ethanol` | 29 | 1.20% / 3.90% / 4.20% | 2.82% / 9.47% / 9.83% |
| ALL | 129 | 1.20% / 8.42% / 17.28% | 1.70% / 8.96% / 17.57% |

## Preview smoke test

The preview with offset 9,120,000 gives values for all ten eligible runs. Its equal
allocation of two runs per model gives pooled medians of 2.06% for the fit and 1.83%
for the mean. The fitted median exceeds the 2% limit calibrated on the model mix of
`alpha_studies`. The preview test excepts that fitted pooled median and judges the mean
against its 2.5% limit. The eight calibration corpora and full holdout judge both rates.
