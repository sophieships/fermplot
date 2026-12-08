# Closure scoring with a matched reference, 2026-12-07

The closure reference takes its inventory, delivery, sampling and gas terms from generator
truth for the inputs the scoring spec reads. [Analysis scoring](../analysis-scoring.md)

## Corpora

Each corpus is a 180-run `alpha_studies` campaign at generator revision
`v4-mechanistic-10`. The calibration corpora use seed offsets of 0, 5,260,000, 7,310,000,
9,870,000, 16,820,000, 21,430,000, 30,270,000 and 34,130,000. Offset 0 uses the original
seeds. The held-out check uses offset 41,890,000.

Generate each corpus from `backend/` using this recipe.

    campaign = build_campaign("alpha_studies")
    runs = [run.model_copy(update={"seed": run.seed + offset}) for run in campaign.runs]
    simulate_campaign(campaign.model_copy(update={"runs": runs}), RunRecipe(seed=42), directory)

The tables use the corpus reader and scoring functions behind `make analysis-scoring`,
with the quantities restricted to `carbon_closure` and `electron_closure`.

## Calibration closure rows

Each score cell lists the median and p95 relative errors. `ecoli_glucose_baseline` exports
no off-gas columns, so the scorer reports `partial_coverage` for all seven runs and counts
them in the pooled row. The tables show the p95 for Bacillus and Penicillium. Both models
have fewer than the 20 runs needed for a p95 verdict.

### Carbon

| Model | Runs per corpus | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 0.90% / 2.26% | 0.58% / 1.96% | 1.12% / 2.75% | 0.54% / 2.57% | 0.84% / 1.36% | 1.30% / 3.88% | 0.53% / 1.76% | 1.13% / 1.97% |
| `cho_fed_batch` | 51 | 0.83% / 2.16% | 0.90% / 2.19% | 0.55% / 2.91% | 0.59% / 2.09% | 0.95% / 2.51% | 0.84% / 2.16% | 0.62% / 2.55% | 0.85% / 2.68% |
| `ecoli_glucose_baseline` | 7 (7 refused) | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused |
| `ecoli_recombinant` | 44 | 1.37% / 2.98% | 1.14% / 3.11% | 1.00% / 2.84% | 0.97% / 2.71% | 1.10% / 2.76% | 0.87% / 3.15% | 1.01% / 2.92% | 1.05% / 2.90% |
| `penicillium_penicillin` | 14 | 1.24% / 3.73% | 0.72% / 1.81% | 1.64% / 4.19% | 0.96% / 2.41% | 0.55% / 3.39% | 0.99% / 2.55% | 0.65% / 2.40% | 0.90% / 3.90% |
| `pichia_methanol` | 20 | 1.52% / 5.06% | 1.50% / 2.62% | 3.51% / 6.55% | 1.65% / 4.71% | 1.84% / 5.82% | 1.25% / 4.61% | 2.33% / 4.57% | 1.23% / 4.62% |
| `yeast_ethanol` | 29 | 1.89% / 5.82% | 1.80% / 4.59% | 2.13% / 5.20% | 1.81% / 5.59% | 2.12% / 5.59% | 1.72% / 5.22% | 2.47% / 5.94% | 2.26% / 5.67% |
| ALL | 180 (7 refused) | 1.24% / 5.82% | 1.10% / 4.35% | 1.14% / 6.55% | 1.00% / 5.11% | 1.10% / 5.76% | 1.12% / 5.22% | 1.08% / 5.38% | 1.13% / 5.16% |

### Electrons

| Model | Runs per corpus | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 2.94% / 4.31% | 3.10% / 5.53% | 2.68% / 5.43% | 2.67% / 4.22% | 3.23% / 3.88% | 2.91% / 7.16% | 2.82% / 4.33% | 2.86% / 4.67% |
| `cho_fed_batch` | 51 | 0.74% / 2.25% | 0.84% / 3.07% | 0.75% / 2.20% | 0.70% / 2.82% | 0.84% / 2.71% | 0.70% / 1.86% | 0.58% / 2.77% | 0.90% / 2.36% |
| `ecoli_glucose_baseline` | 7 (7 refused) | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused | refused / refused |
| `ecoli_recombinant` | 44 | 1.36% / 3.23% | 1.01% / 3.55% | 1.14% / 3.50% | 1.09% / 2.60% | 1.22% / 2.63% | 1.00% / 3.41% | 0.91% / 2.56% | 0.89% / 3.31% |
| `penicillium_penicillin` | 14 | 1.42% / 3.94% | 0.88% / 2.45% | 1.77% / 3.80% | 0.72% / 3.36% | 0.60% / 3.52% | 1.26% / 2.41% | 0.50% / 2.07% | 1.05% / 3.48% |
| `pichia_methanol` | 20 | 0.60% / 4.58% | 0.82% / 2.09% | 1.53% / 4.18% | 1.10% / 3.18% | 1.53% / 3.77% | 0.81% / 2.93% | 1.59% / 3.61% | 0.83% / 3.56% |
| `yeast_ethanol` | 29 | 2.45% / 7.14% | 2.41% / 7.10% | 2.64% / 5.65% | 2.78% / 7.29% | 2.26% / 6.53% | 1.92% / 6.60% | 3.21% / 7.42% | 2.87% / 7.82% |
| ALL | 180 (7 refused) | 1.34% / 6.14% | 1.28% / 5.95% | 1.21% / 5.65% | 1.29% / 6.40% | 1.35% / 6.00% | 1.28% / 6.60% | 1.20% / 6.94% | 1.27% / 6.63% |

## Limits

For each element and model, and separately for `ALL`, take the largest observed median
and p95 across the eight calibration corpora. Increase each by 25% and round up to the
nearest half percentage point. The baseline E. coli row inherits the pooled limits.
Each cell lists the median and p95. All 14 judged closure rows pass in each calibration
corpus.

| Model | Carbon calibration maxima | Carbon limits | Electron calibration maxima | Electron limits |
| --- | --- | --- | --- | --- |
| `bacillus_secreted` | 1.30% / 3.88% | 2% / 5% | 3.23% / 7.16% | 4.5% / 9% |
| `cho_fed_batch` | 0.95% / 2.91% | 1.5% / 4% | 0.90% / 3.07% | 1.5% / 4% |
| `ecoli_glucose_baseline` | refused / refused | 2% / 8.5% | refused / refused | 2% / 9% |
| `ecoli_recombinant` | 1.37% / 3.15% | 2% / 4% | 1.36% / 3.55% | 2% / 4.5% |
| `penicillium_penicillin` | 1.64% / 4.19% | 2.5% / 5.5% | 1.77% / 3.94% | 2.5% / 5% |
| `pichia_methanol` | 3.51% / 6.55% | 4.5% / 8.5% | 1.59% / 4.58% | 2% / 6% |
| `yeast_ethanol` | 2.47% / 5.94% | 3.5% / 7.5% | 3.21% / 7.82% | 4.5% / 10% |
| ALL | 1.24% / 6.55% | 2% / 8.5% | 1.35% / 6.94% | 2% / 9% |

## Held-out check

The closure scorer checks the 41,890,000 offset against the limits from the eight
calibration corpora. All 14 judged closure rows pass. Each score cell lists the median
and p95 relative errors.

| Model | Runs | Carbon | Electrons |
| --- | --- | --- | --- |
| `bacillus_secreted` | 15 | 0.92% / 1.76% | 2.97% / 4.38% |
| `cho_fed_batch` | 51 | 0.84% / 2.67% | 0.89% / 2.64% |
| `ecoli_glucose_baseline` | 7 (7 refused) | refused / refused | refused / refused |
| `ecoli_recombinant` | 44 | 0.67% / 2.42% | 0.68% / 2.63% |
| `penicillium_penicillin` | 14 | 0.82% / 2.84% | 1.06% / 2.89% |
| `pichia_methanol` | 20 | 2.13% / 6.48% | 1.66% / 4.29% |
| `yeast_ethanol` | 29 | 2.48% / 5.35% | 2.63% / 6.90% |
| ALL | 180 (7 refused) | 1.02% / 6.48% | 1.29% / 6.19% |
