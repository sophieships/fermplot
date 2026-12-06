# Effects reference computations

The 27 fixtures cover 36 fits and nine named rank refusals. They use constructed
polynomials, PCG64 normal draws, and responses rounded to three decimals. K and Q3
exponentiate the noisy polynomial before rounding and fit on the log scale. The
fixtures contain the inputs, truth, seed, binary64 results, and library versions.

The generator commits are `3d633f76bae89099677e4c6ebc238562051d987d` for the two-level
reference and `a0a62be3a98721414f9f367e217c8ee0190acc83` for the surface reference.
The measurements use NumPy 2.3.5, SciPy 1.16.3, and statsmodels 0.15.0.

## Method

The coded algebra and natural-unit SVD compute fit statistics independently.
The SVD transforms the fitted coefficients and covariance to coded units.
Both use monomial divisibility for Type II comparisons. The statsmodels fits
use explicit nested models and linear contrasts.

Numeric predictions average the model rows equally over blocks. The fit reports
a confidence interval for the mean and a prediction interval for one new run.
For a log fit it exponentiates the estimate and both interval endpoints.

Each categorical combination has a hull of its fitted numeric coordinates.
The run label also recognizes supplied runs with missing responses.
The facet tests use a signed-distance tolerance of 1e-9 coded units. The independent
linear program allows a 1e-9 discrepancy per coded coordinate in the convex combination.
Cube, octagon, and cuboctahedron cases use explicit face inequalities.

The exact optimum checks the unconstrained stationary point and the
stationary points of every simplex face, including vertices. On a flat
stationary direction an equal-value point also occurs on a lower-dimensional face.
The grid check filters the coded box by the hull and refines several feasible starts.
It uses constrained optimization and solves the tangent gradient on the local face.
Statsmodels evaluates intervals at the exact optimum.

Equivalence uses the 90% interval at the default 5% test level. Both limits
must lie strictly inside the margins. The TOST p-value is the larger of the
one-sided p-values. The log-scale fit tests log margins and reports ratios.

## Designs and degrees of freedom

The triples give residual, pure-error, and lack-of-fit df in that order.
Multiple triples follow the model order shown in the same row.

| Design | Seed | Fitted n | Models and df | Check |
| --- | ---: | ---: | --- | --- |
| A1 | 47123 | 12 | Main 8/3/5, two-factor 5/3/2 | Curvature and lack of fit |
| A2 | 47123 | 12 | Main 8/3/5, two-factor 5/3/2 | Null curvature with a planted interaction |
| A3 | 47129 | 19 | Main 15/10/5, two-factor 12/10/2 | Replicated corners |
| A-corners | 47129 | 16 | Numeric and categorical two-factor 9/8/1 | Equal marginal contrasts |
| B4 | 47147 | 8 | Main 3/0/3, AB or CD 2/0/2 | Exact AB–CD alias and two named refusals |
| B4-center | 47147 | 10 | Main 5/1/4, AB or CD 4/1/3 | Center contrast with the same alias |
| B5 | 47159 | 8 | Main 2/0/2 | First interaction aliases D |
| B5-center | 47159 | 10 | Main 4/1/3 | Quarter-fraction curvature |
| C12 | 47207 | 12 | Main 5/0/5 | Unused-column SS and ±1/3 aliases |
| C20 | 47237 | 20 | Main 10/0/10 | Unused-column SS and −0.6/±0.2 aliases |
| D1 | 58109 | 20 | Quadratic 10/5/5 | Interior maximum |
| D2 | 58117 | 20 | Quadratic 10/5/5 | Exterior stationary point, face maximum |
| D3 | 58129 | 20 | Quadratic 10/5/5 | Saddle, edge minimum |
| E | 58141 | 13 | Quadratic 7/4/3 | Octagonal hull, box corner outside |
| E2 | 58153 | 14 | Quadratic 7/4/3 | Orthogonal blocking and block-averaged prediction |
| E3 | 58141 | 12 of 13 | Quadratic 6/4/2 | Missing positive axial response, clipped hull |
| F | 58169 | 15 | Quadratic 5/2/3 | Cuboctahedral hull, maximum on a triangular face |
| G | 58187 | 13 | Main 6/0/6 | Folded conference matrix, square correlation 2/15 |
| G2 | 58199 | 15 | Main 10/2/8 | Four retained columns, three centers, square correlation 0.4 |
| H1 | 47261 | 9 | Main 6/4/2 | Adjusted curvature SS 0.789346 versus run-mean SS 0.589698 |
| H2 | 58211 | 10 | Two-factor 3/0/3 | Strain-specific hulls, coincident square columns |
| I | 47123 | 11 of 12 | Main 7/3/4 | Missing corner |
| J | 47293 | 12 | Main 7/2/5, two-factor 4/2/2 | Additive block plus point means for pure error |
| K | 58219 | 20 | Quadratic 10/5/5 | Interior maximum of the geometric mean |
| Q1 | 58231 | 8 | Main 6/6/0 | Equivalent difference |
| Q2 | 58243 | 8 | Main 6/6/0 | Effect CI covers zero, equivalence interval crosses a margin |
| Q3 | 58267 | 16 | Main 12/11/1 | Block-adjusted ratio against 0.80–1.25 |

Zero pure-error df prevents the lack-of-fit F test even when lack-of-fit df is positive.
G and G2 refuse the full quadratic. H2 also refuses it because the two square columns
coincide across its corners and centers.

## Optima

The coordinates use coded units. The intervals and values are on the response scale.

| Design | Coded location | Estimate | 95% confidence interval | 95% prediction interval | Boundary |
| --- | --- | ---: | --- | --- | --- |
| D1 | (0.233717, −0.278072, 0.185507) | 3.582184 | [3.543367, 3.621002] | [3.464505, 3.699864] | No |
| D2 | (1, 0.461091, 0.131545) | 4.892615 | [4.809167, 4.976063] | [4.745569, 5.039662] | Yes |
| D3 | (−0.033587, 1, −1) | 2.088518 | [1.998680, 2.178355] | [1.949416, 2.227619] | Yes |
| E | (0.855774, 0.076856) | 5.283540 | [5.242872, 5.324208] | [5.207637, 5.359443] | No |
| E2 | (0.894124, 0.058822) | 5.660886 | [5.563518, 5.758253] | [5.485965, 5.835806] | No |
| E3 | (0.707107, 0.062619) | 5.242287 | [5.195258, 5.289315] | [5.166393, 5.318180] | Yes |
| F | (0.750904, 0.443967, 0.805129) | 6.413381 | [6.317039, 6.509723] | [6.237182, 6.589579] | Yes |
| K | (0.261964, −0.244780, 0.227764) | 36.700149 | [35.392665, 38.055935] | [32.879847, 40.964331] | No |

## Agreement

These are the largest absolute differences between applicable paths across both
fixture sets. C denotes coded algebra, S natural-unit SVD, and M statsmodels.
Numeric comparisons use relative tolerance 1e-9 and absolute tolerance 1e-12.
The relative p-value tolerance is 1e-8. The exact and grid location tolerances
are 1e-7 and 1e-6 coded units.

| Quantity | Paths | Largest absolute difference |
| --- | --- | --- |
| Coefficient / SE | C contrasts, S affine map, M OLS | 4.40e-13 / 8.94e-15 |
| Residual SS / residual SD | C contrast SS, S and M residuals | 2.24e-14 / 1.06e-14 |
| Type II SS / F / p | C partial contrasts, S and M nested fits | 4.64e-14 / 5.80e-9 / 4.11e-12 |
| Two-level contrast / SE / interval endpoint | C coded rows, S natural rows, M t test | 1.19e-13 / 7.44e-15 / 8.19e-12 |
| Resolution threshold / detectable effect | C noncentral t, S noncentral F, M t intervals and noncentral F | 8.19e-12 / 8.65e-12 |
| Pure-error SS | C grouped and block-adjusted, S and M saturated fits | 5.55e-17 |
| Lack-of-fit SS / F / p | C, S, M subtraction and pure-error tests | 2.24e-14 / 2.41e-11 / 1.97e-13 |
| Curvature SS / F / p | C partial indicator, S and M extra fits | 2.23e-14 / 7.05e-11 / 1.31e-13 |
| Run-mean curvature SS | C balanced formula, S and M two-mean fits | 2.78e-15 |
| Alias matrix / correlation | C cross-products, S alias regression and Pearson correlation | 3.77e-15 / 2.22e-16 |
| Prediction / confidence limit / prediction limit | C coded covariance, S natural covariance, M prediction results | 3.66e-13 / 5.22e-13 / 6.11e-13 |
| Canonical stationary point / eigenvalue | C coefficient extraction and direct solve, S stencil and eigensystem | 1.38e-13 / 9.13e-15 |
| Optimum coordinate | C face enumeration, S grid and local refinement | 3.60e-14 |
| Optimum value / confidence limit / prediction limit | C, S, M | 2.98e-13 / 4.19e-13 / 6.47e-13 |
| Equivalence estimate / SE / interval endpoint / p | C pooled or blocked contrast, S fitted contrast, M TOST and t test | 2.70e-15 / 6.94e-17 / 2.74e-15 / 4.33e-15 |
| df, hull flags, optimum labels, verdicts, and refusals | C and S, plus M where applicable | Exact agreement |

## Regeneration

Run from `backend/`. Each pair produces byte-identical JSON files within the pair.

```sh
uv run --locked --no-dev python -m scripts.effects_reference --out <plain-a>
uv run --locked --no-dev python -m scripts.effects_reference --out <plain-b>
diff -r <plain-a> <plain-b>
uv run --locked --no-dev --group reference python -m scripts.effects_reference --statsmodels --out <checked-a>
uv run --locked --no-dev --group reference python -m scripts.effects_reference --statsmodels --out <checked-b>
diff -r <checked-a> <checked-b>
```

Pass a fixture round's recorded `--commit` to reproduce its provenance bytes.
The unit test checks both numerical paths and the recorded statsmodels values
with the standard test dependencies.

## Public method references

- NIST/SEMATECH sections 1.3.5.18 and 5.3.3.4–5.3.3.5 give the factorial contrast
  and screening checks. Plackett and Burman describe the cyclic construction.
  [Yates algorithm](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35i.htm),
  [Fractional factorials](https://www.itl.nist.gov/div898/handbook/pri/section3/pri334.htm),
  [Screening](https://www.itl.nist.gov/div898/handbook/pri/section3/pri335.htm),
  [Plackett and Burman, 1946](https://studylib.net/doc/29028756/the-design-of-optimum-multifactorial-experiments---plackett).
- NIST sections 5.3.3.6.1, 5.3.3.6.2, and 5.3.3.6.4 give the composite,
  Box–Behnken, and blocking checks. Box and Behnken describe the incomplete factorial construction.
  [Composite designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3361.htm),
  [Box–Behnken designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3362.htm),
  [Orthogonal blocking](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3364.htm),
  [Box and Behnken, 1960](https://www.stat.cmu.edu/technometrics/59-69/VOL-02-04/v0204455.pdf).
- Jones and Nachtsheim's design properties check the definitive screening aliases.
  Xiao, Lin, and Bai's proposed-design section gives the folded conference construction.
  [Jones and Nachtsheim, 2011](https://www.jmp.com/content/dam/jmp/documents/en/white-papers/definitive-screening.pdf),
  [Xiao, Lin, and Bai, 2012](https://www.stat.purdue.edu/~dkjlin/documents/publications/2012/2012_JQT.pdf).
- NIST sections 5.3.3.7 and 4.4.4.6 give the center and lack-of-fit tests.
  Montgomery's tenth edition covers these in sections 6.8 and 10.8.
  [Center points](https://www.itl.nist.gov/div898/handbook/pri/section3/pri337.htm),
  [Lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm),
  [Montgomery contents](https://www.wiley.com/en-us/Design-and-Analysis-of-Experiments-10th-Edition-p-9781119722106).
- NIST sections 5.4.7.3 and 5.5.3.1.4 check quadratic modeling and canonical analysis.
  Sections 4.5.1.1 and 4.5.1.2 give the mean and single-run intervals.
  [Quadratic fit](https://www.itl.nist.gov/div898/handbook/pri/section4/pri473.htm),
  [Canonical analysis](https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm),
  [Confidence interval](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd511.htm),
  [Prediction interval](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd512.htm).
- SciPy documents the linear-program constraints, hull simplices, and local solver used here.
  [Linear programming](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.linprog.html),
  [Convex hull](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.ConvexHull.html),
  [SLSQP](https://docs.scipy.org/doc/scipy/reference/optimize.minimize-slsqp.html).
- The SciPy definitions of noncentral t and noncentral F check the two power calculations.
  Statsmodels documents its mean and observation interval calculation.
  [Noncentral t](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.nct.html),
  [Noncentral F](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ncf.html),
  [OLS prediction](https://www.statsmodels.org/stable/generated/statsmodels.regression.linear_model.OLSResults.get_prediction.html).
- Schuirmann's two one-sided tests section gives the pooled variance and decision rule.
  Statsmodels documents the corresponding library check.
  [Schuirmann, 1987](https://errorstatistics.com/wp-content/uploads/2014/06/schuirmann.pdf),
  [statsmodels TOST](https://www.statsmodels.org/stable/generated/statsmodels.stats.weightstats.ttost_ind.html).
