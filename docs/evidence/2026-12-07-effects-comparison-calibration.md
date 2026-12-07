# Effects comparison calibration, 2026-12-07

The calibration ran at commit `770c24d34b3ebc0d3087a60c5fd971a7880f0bdd` with
study model version 12, evaluator version 3, and generator revision
`v4-mechanistic-10`.

## Pilot campaigns

From `backend/`, run the instrument in one process.

```sh
uv run python -m scripts.study_calibration --campaigns 2 --truth-replicates 12 --workers 1 --out <dir>/result.json
```

The base seed was 2107000000. The run completed two planted campaigns, two null
campaigns, and 12 truth draws. It used the pilot's 28 units per campaign. The null
campaigns also fit a model with an unused factor. All 24 fits completed. Each model
fits both responses on the raw and log scales.

The temperature comparisons used 30 °C as the declared control. The IPTG
comparisons used all pairs. The instrument estimated the expected fitted contrast
from the truth draws. A family covered when all its 95% intervals contained their
expected fitted contrasts.

| Comparison family | Planted campaigns | Null campaigns |
| --- | ---: | ---: |
| Dunnett, induction temperature | 8 of 8 (100%) | 16 of 16 (100%) |
| Tukey–Kramer, IPTG | 8 of 8 (100%) | 15 of 16 (93.75%) |
| Pointwise, unused factor | — | 8 of 8 (100%) |

The unused factor had zero false calls in eight fits. The pilot counts are
descriptive because several fits share each campaign.

## Known-null check

From `backend/`, run `uv run python -m scripts.study_calibration --known-null`.

A separate check fitted 2,000 draws from independent standard normal values.
Each draw had four groups of sizes 2, 3, 4, and 5. The random seed was 333. The
Dunnett family used the group of size 3 as its control. A false call means that
at least one interval in a family excluded zero.

| Comparison family | Families covering zero in every interval | Families with a false call |
| --- | ---: | ---: |
| Dunnett | 1,893 of 2,000 (94.65%) | 107 of 2,000 (5.35%) |
| Tukey–Kramer | 1,906 of 2,000 (95.30%) | 94 of 2,000 (4.70%) |

## Reference intervals

SciPy 1.16.3 supplied the independent unequal-group reference values. The
reference used `scipy.stats.dunnett` with seed 20261207 for three groups and seed 1
for four groups. It used `scipy.stats.tukey_hsd` for the all-pairs intervals.
The tests record the interval endpoints as literals, including Tukey–Kramer
intervals transformed back from natural logs.
