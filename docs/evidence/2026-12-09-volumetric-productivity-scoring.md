# Volumetric productivity scoring, 2026-12-09

Both variants evaluate the exported broth assay against the generator's clean
product inventory, analytical sample mass, and working volume. The assay and pool
mapping is declared in [analysis scoring](../analysis-scoring.md#what-each-row-computes).
CHO is included.

## Corpora and limits

Each corpus has 180 runs from `alpha_studies` at generator revision
`v4-mechanistic-16` (truth commit `cac1b5c0f`). The calibration seed offsets are
0 and 7,310,000. The held-out offset is 41,890,000. To reproduce, call
`build_campaign("alpha_studies")`, add the offset to each run seed, and call
`simulate_campaign` with `RunRecipe(seed=42)`. Select the two productivity quantities
from `scripts.analysis_scoring.quantities.QUANTITIES`.

The limits were fixed before the holdout was scored. For each quantity and model,
including `ALL`, take the larger of the two calibration medians and the larger of the
two p95s. Multiply each by 1.25 and round up to the next half percentage point. The
median is judged at 10 runs and p95 at 20 runs. The tables report both statistics
at all sample sizes.

## Final pre-harvest volume

Each score and limit lists median and p95 relative error.

| Model | Runs | Calibration 0 | Calibration 7,310,000 | Limit | Holdout | Holdout verdict |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `bacillus_secreted` | 15 | 4.70% / 19.10% | 4.23% / 11.21% | 6.00% / 24.00% | 3.95% / 9.44% | Pass |
| `cho_fed_batch` | 51 | 3.64% / 9.44% | 3.54% / 11.20% | 5.00% / 14.00% | 5.05% / 15.12% | Breach |
| `ecoli_glucose_baseline` | 7 | 7.24% / 10.43% | 4.48% / 9.11% | 9.50% / 13.50% | 8.60% / 15.10% | Too few runs |
| `ecoli_recombinant` | 44 | 3.71% / 14.81% | 4.30% / 15.68% | 5.50% / 20.00% | 4.42% / 10.45% | Pass |
| `penicillium_penicillin` | 14 | 3.31% / 13.10% | 5.11% / 13.07% | 6.50% / 16.50% | 3.96% / 11.88% | Pass |
| `pichia_methanol` | 20 | 3.44% / 9.40% | 3.31% / 11.59% | 4.50% / 14.50% | 3.84% / 13.98% | Pass |
| `yeast_ethanol` | 29 | 2.84% / 9.51% | 3.48% / 9.57% | 4.50% / 12.00% | 2.73% / 8.21% | Pass |
| ALL | 180 | 3.56% / 10.83% | 3.94% / 11.59% | 5.00% / 14.50% | 4.32% / 11.95% | Pass |

## Culture average

Each score and limit lists median and p95 relative error.

| Model | Runs | Calibration 0 | Calibration 7,310,000 | Limit | Holdout | Holdout verdict |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `bacillus_secreted` | 15 | 4.72% / 18.75% | 4.19% / 10.99% | 6.00% / 23.50% | 3.90% / 8.08% | Pass |
| `cho_fed_batch` | 51 | 3.69% / 9.33% | 3.56% / 11.22% | 5.00% / 14.50% | 5.02% / 15.14% | Breach |
| `ecoli_glucose_baseline` | 7 | 7.03% / 9.78% | 4.41% / 8.61% | 9.00% / 12.50% | 8.31% / 14.67% | Too few runs |
| `ecoli_recombinant` | 44 | 3.45% / 14.07% | 4.08% / 15.35% | 5.50% / 19.50% | 4.35% / 10.23% | Pass |
| `penicillium_penicillin` | 14 | 3.25% / 12.30% | 5.00% / 12.27% | 6.50% / 15.50% | 3.96% / 11.89% | Pass |
| `pichia_methanol` | 20 | 3.26% / 9.09% | 3.27% / 10.94% | 4.50% / 14.00% | 3.13% / 13.43% | Pass |
| `yeast_ethanol` | 29 | 2.67% / 8.99% | 3.06% / 8.92% | 4.00% / 11.50% | 2.53% / 7.75% | Pass |
| ALL | 180 | 3.45% / 10.83% | 3.63% / 11.22% | 5.00% / 14.50% | 4.17% / 11.77% | Pass |

There were no refusals on either calibration corpus or the holdout.

## CHO holdout diagnostic

Regenerate the dense trajectories for the same 51 held-out CHO runs. At each exported
product assay time, substitute the clean concentration using the generator's sampling
lookup. Keep the assay times, observed volume and sample counter, harvest event, and
opening declaration fixed, then score both variants again. Repeat with only the
harvest concentration substituted. Every run has a product reading at the harvest.

Signed error is `(estimate − truth) / |truth|`. Absolute p95 uses nearest rank. Values
below the table's precision are shown as zero.

| Variant | Product input | Signed mean | Signed median | Absolute p95 | Absolute maximum |
| --- | --- | ---: | ---: | ---: | ---: |
| Final pre-harvest | Observed | +0.2332% | −0.7863% | 15.1242% | 15.5484% |
| Final pre-harvest | Clean at every assay | 0.0000% | 0.0000% | 0.0000% | 0.0000% |
| Final pre-harvest | Clean at harvest | 0.0000% | 0.0000% | 0.0000% | 0.0000% |
| Culture average | Observed | +0.2257% | −0.7982% | 15.1408% | 15.3395% |
| Culture average | Clean at every assay | −0.0039% | −0.0018% | 0.0554% | 0.0663% |
| Culture average | Clean at harvest | −0.0048% | −0.0019% | 0.0738% | 0.1348% |

Three runs per variant exceeded 12% absolute error with observed product. Substituting
clean product brings all three to within 0.029% in both variants. The signed errors
center near zero, and replacing just the harvest reading removes nearly all of the
spread. Harvest assay noise accounts for the breach. Both CHO breaches stand at the
locked limits and enter cross-corpus recalibration (#609).
