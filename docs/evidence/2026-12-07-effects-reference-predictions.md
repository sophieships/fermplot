# Effects reference predictions, 2026-12-07

The fixtures were computed at commit `35896fb7e13a0f708fc8aece01a69a5007cf4f54`
with NumPy 2.3.5, SciPy 1.16.3, and statsmodels 0.15.0. They record the
supported region and prediction-limit decisions D36 and D37. [Spec #423](https://github.com/sophieships/fermplot/issues/423).

## Methods

For each response, the reference uses the fitted numeric extremes, including
axial points, and the fitted categorical combinations. The prediction row's
leverage must be at most the largest run leverage times `1 + 1e-9`. The
lost-corner fixture repeats a two-factor, two-level design and omits the response
at both all-high runs. [Montgomery, Peck, and Vining, chapter 3](https://www.wiley.com/en-au/introduction-to-linear-regression-analysis-6th-edition-p-9781119578758).

Predictions weight each block equally unless the request names a block. The
confidence interval uses standard error `s × √h`. The two-sided prediction
interval for a mean of `m` new runs uses `s × √(h + 1/m)`. The one-sided
bounds for one run use the one-tail Student t critical value. A single limit
uses those bounds, and a range uses the two-sided interval for one run.
Statsmodels checks the intervals using a separate coded OLS fit.
[Searle, Speed, and Milliken (1980)](https://doi.org/10.1080/00031305.1980.10483031).

For each fitted categorical combination, the search scores a dense grid
inside the fitted box and optimizes with the leverage inequality. SLSQP starts
from the best six feasible grid points, every distinct fitted setting, the box
center, and the stationary point when supported. The search rechecks each
candidate's feasibility and breaks ties in coded lexicographic order. The
natural-unit fit reconstructs the objective from a symmetric stencil.
[Kraft (1988), via SciPy SLSQP](https://docs.scipy.org/doc/scipy-1.16.3/reference/optimize.minimize-slsqp.html).

## Results

| Setting | Quantity | Reference result |
| --- | --- | --- |
| F cube corner | Leverage and run maximum | 1.395833 / 0.750000, hidden extrapolation |
| Lost corner | Leverage and run maximum | 1.500000 / 0.500000, hidden extrapolation |
| C12 all-high corner | Leverage and run maximum | 0.583333 / 0.583333, supported and untested |
| C12 midpoint | Leverage and support | 1/12, supported and untested |
| C12 midpoint | Estimate and 95% prediction interval | 6.873083, [5.130851, 8.615316] |
| E2 center, average block | Estimate and leverage | 5.080167, 1/6 |
| E2 center, average block | 95% confidence interval | [5.020842, 5.139492] |
| E2 center, average block | One-sided 95% bounds | [4.954408, 5.205925] |
| E2 center, average block | Two-sided 95% prediction interval | [4.923208, 5.237126] |
| E2 center, average block | Maximum 5.2 | Unknown, previously fail |
| E2 center, late block | Estimate and leverage | 5.488452, 0.238095 |
| F at (1, 1, 0) | Estimate, 95% prediction interval, and support | 6.044125, [5.848966, 6.239284], tested |
| F at natural (3.1, 1.5, 6.05) | Leverage, estimate, and 95% interval for three runs | 0.745465, 6.537932, [6.384703, 6.691161] |
| F maximum | Coded setting, estimate, and leverage | (0.887968, 0.638903, 0.959097), 6.538886, 0.750000 |
| F minimum | Coded setting, estimate, and leverage | (−0.891563, −0.961130, −0.629029), 2.742206, 0.750000 |
| F at (1, 0.784, 1) | Leverage and support | 1.082817, hidden extrapolation |
| Acetate maximum 2 g/L | Upper bound 2.1, upper bound 1.9, lower bound 2.05 | Unknown, pass, fail |

At the confirmation setting, runs of 6.50, 6.62, and 6.41 have a mean of 6.51
inside the interval for three runs. For the acetate example, a 1.6 g/L estimate
is consistent with both upper-bound examples. The 2.05 g/L lower endpoint
tests failure separately because it exceeds that estimate.

The independent F check evaluates 101 points per axis. Of 1,030,301 settings,
1,002,277 meet the leverage bound at the grid check's rounding tolerance.
Its highest and lowest predicted responses are 6.537615 and 2.744997.
The refined extrema improve both grid values and meet the leverage bound
within rounding tolerance. Two planted surfaces favoring different cube
corners each return a supported setting away from the corner. D6 gives
an interior six-factor maximum of 5.868181.

## Commands

Regenerate from `backend/`. Use the recorded commit when regenerating from a
later checkout.

```sh
uv run --locked --no-dev --group reference python -m scripts.effects_reference \
  --statsmodels --out tests/fixtures/effects_reference
```

Run verification from the repository root.

```sh
make test-unit TEST_PATHS="tests/test_effects_reference.py tests/test_effects_reference_optima.py tests/test_study_effects_reference.py"
make ci-backend-unit
make ci-backend-docstyle
make ci-doc-style
make lint-imports
make metrics-ratchet
uvx --from git+https://github.com/sophieships/repo-gates@acb8a0163e3dcedbe71497e406925723456eab2b repo-gates file-size --range origin/main HEAD
uvx --from git+https://github.com/sophieships/repo-gates@acb8a0163e3dcedbe71497e406925723456eab2b repo-gates size --base origin/main
```
