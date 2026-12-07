# Effects Hsu calibration, 2026-12-07

The calibration ran at commit `84ebe289c3d3d6fe531b4f39d0b13a18091ed22e` with
study model version 14, evaluator version 3, Python 3.13.11, NumPy 2.3.5, and
SciPy 1.16.3.

Run from the repository root.

```sh
cd backend && UV_NO_SYNC=1 uv run python -m scripts.study_calibration --known-null
```

The run used NumPy seed 333 and 2,000 independent draws. Each draw had four
normal groups `a` through `d` of sizes 2, 3, 4, and 5 and standard deviation 1.
The cases share the same noise draws. The test level was 0.05 and the fitted
multivariate `t` integration used seed 0.

## Hsu with a unique best

Hsu maximized the response with no declared control. Each planted case gives one
group mean 1.00 and the other groups mean 0. The near-tie case gives group `d`
mean 0.05 and the other groups mean 0. The family count is the number of draws
with either false call. Both false calls can occur in one draw.

| Case | True best | True best called **Not the best** | Another level called **The best** | Families with either false call |
| --- | --- | ---: | ---: | ---: |
| Planted, margin 1.00 | `d` (n = 5) | 3 | 3 | 3 of 2,000 (0.15%) |
| Planted, margin 1.00 | `a` (n = 2) | 9 | 3 | 9 of 2,000 (0.45%) |
| Near tie, margin 0.05 | `d` (n = 5) | 91 | 18 | 91 of 2,000 (4.55%) |

## Equal means

All groups had mean 0. Dunnett used group `b` as the control. A pairwise family
errs when any contrast is detected.

| Measure | Draws |
| --- | ---: |
| Dunnett family false calls | 107 of 2,000 (5.35%) |
| Tukey–Kramer family false calls | 94 of 2,000 (4.70%) |
| Hsu exact-tie label frequency, any **Not the best** call | 302 of 2,000 (15.10%) |

In the exact-tie case, the inference `μᵢ ≤ maxⱼ≠ᵢ μⱼ` holds for every level, so
the Hsu row shows how often the label appears when all means are tied.

## Reference intervals

The reference calculation uses `scipy.stats.dunnett` 1.16.3 with
`alternative="greater"` and seed 20261207. For each choice of control, it shifts
the other samples to a common trial `t` statistic and solves for an adjusted
p-value of 0.05. These shifts preserve each sample's residual variation.
It then uses those critical values and the pooled one-way standard errors to
form the constrained intervals. The critical values and endpoint pins are Monte
Carlo estimates rounded to four decimal places. The balanced case gives 2.2875 for
each control. The unequal case gives 2.2725, 2.3272, 2.3576, and 2.3763 for sizes
2, 3, 4, and 5, respectively. The tests compare the raw and back-transformed bounds
with an absolute tolerance of 0.0001 to allow for integration and rounding.
