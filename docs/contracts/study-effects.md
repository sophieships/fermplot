# Experiment effects

**Status:** Pure module, experiment read and the experiment's Effects tab, 2026-11-16, on the terms
accepted in [#2107](https://github.com/sophieships/fermplot/issues/2107). The read fits on
request. Effects captures retain the response and its model version.

`backend/app/services/effects/fit/model.py` fits one model to one response of one experiment and
returns either the fit or a named refusal with no number. It is the one inferential method
the [scientific workbench](scientific-workbench.md) accepts.

## Inputs

- **Units.** A unit is what the fit counts one time: one `independent` design unit, or
  one replicate group of `grouped` design units. A unit has an ID, optional block and
  whole-plot labels, one level per declared factor (text) and its values. Units within
  a labelled whole plot share its randomization. Group members share a whole-plot
  label, just as they share a block label. A unit from a replicate group has one value for each run of
  the group; a missing value is `None`. Each unit says whether each of its design units
  has a declared replicate kind. The [experiment read](#the-experiment-read) groups runs into
  units.
- **Factors.** The declared factor names and kinds, in the order results report them.
- **Scale.** `raw` or `log` (natural logarithm), declared on the response when it is
  created (see [the experiment read](#the-experiment-read)) and reported with every result. It is
  never chosen from a fit.
- **Confidence level and power.** The read takes both from the experiment's pinned
  [convention version](analysis-conventions.md). The test level is one minus the
  confidence level. Version 1 gives 95% intervals, a 5% test level, and 80% power.

The designed blocks and levels are those of every unit given, including units left out.
A factor's levels are ordered by value when every level reads as a finite decimal, and as
text otherwise; units with no block label form one block, ordered first. The first level
in that order is the reference for categorical coefficients. The model uses the same
coding for all comparison families.

## The unit

A unit's response is the mean of its present values on the analysis scale: on the log
scale the mean of the logarithms, which is the geometric mean of the values.
A unit with no present value still declares the design. The fit counts an executed unit
with no present value as `missing_response`. An executed unit whose replicate structure
is undeclared refuses the whole fit.

The Effects tab counts each fitted unit once and counts only the runs whose values
contributed to those units. A run with no value can still appear among its group's run IDs.

## The model

The [Effects models contract](study-effects-models.md) defines the candidate terms,
coding, model suggestion, and canonical analysis.

## Saturated two-level designs

A fitted model with zero residual degrees of freedom reports an exploratory
screening fit when it has full rank, every factor has two designed levels, and
the effect estimates are uncorrelated with equal standard errors. Effects
checks that the Gram matrix of the ±1 effect columns after adjustment for the
intercept and blocks is a positive multiple of the identity, within a relative
tolerance of 10⁻¹². Block terms use degrees of freedom and are excluded from
the effect count. fermPlot requires at least seven effects, the smallest
count in [Lenth (1989), “Quick and Easy Analysis of Unreplicated
Factorials,” *Technometrics* 31:469–473, Table 1][lenth].

A main effect is the difference between the second and first fitted level
means in design order. An interaction uses the product of its factors' ±1
codes. Both contrasts are twice the corresponding coefficient in the ±1 model.
The read records the default rule `lenth_screening` version 1 in its choices.
For the `m` contrasts `c`, Lenth's method uses:

- `s₀ = 1.5 × median(|c|)`.
- `PSE = 1.5 × median(|c| where |c| < 2.5 × s₀)`. When `s₀ = 0`, Effects
  uses zero, the limit as the median approaches zero.
- `d = m / 3`, with fractional degrees of freedom retained.
- `ME = t(1 − α/2, d) × PSE` and `SME = t(γ, d) × PSE`, where
  `γ = (1 + (1 − α)^(1/m)) / 2` and `α` is the pinned test level.

The half-normal plot introduced by [Daniel (1959)][daniel] uses
`Φ⁻¹(0.5 + 0.5 × (i − 0.5) / m)`, the midpoint plotting position, for the
`i`th smallest absolute contrast. Ties
follow model order. The read gives each term's contrast, magnitude and
plotting position and flags magnitudes strictly greater than ME or SME.
On the log scale, the read gives the signed contrast, its magnitude, PSE,
ME, and SME in log units in `log_*` fields and exponentiates them for
reporting as ratios. The plot uses the magnitude ratio on that scale.

The fit has kind `exploratory` and the tab shows “Exploratory: noise
estimated from the effects,” the half-normal plot with both margins, and a
table marking effects beyond ME. Probabilities, intervals, detection
thresholds, detection calls, and power require residual degrees of freedom.
The usual Effects report below applies when those degrees of freedom are
available.

The external reference is [Lenth (1989), Example IV, Tables 2–3][lenth],
with PSE 0.114, ME 0.29, and SME 0.60 as printed in Section 3.

[lenth]: https://stat.cmu.edu/technometrics/80-89/VOL-31-04/v3104469.pdf
[daniel]: https://doi.org/10.1080/00401706.1959.10489866

## What it reports

**Omitted interactions.** A main-effects fit names every two-factor interaction as
assumed absent. The alias calculation uses each numeric factor's linear column. For
categories it uses each nonreference level's indicator minus `1 / number of levels`.
An interaction column is the product of two such columns. A null level in an alias
identifies a numeric linear column.
The reported correlation is signed Pearson `r` over the units that supplied the response.
The contrast columns use the levels and coding of the admitted design.
Each omitted column lists its nonzero correlations with main-effect columns.
The read also lists exact aliases between columns of different
omitted interactions once, in model order. An absolute correlation of one is a full
alias. Other nonzero correlations with main effects are partial aliases. Zero correlations
are implicit. The calculation treats correlations within `10⁻¹²` of zero or unit magnitude
as rounding error and skips constant columns.

**Residual.** Standard deviation `s`, degrees of freedom `n − p` (units used minus
columns) and sum of squares, on the analysis scale.

**Fit checks.** Each fitted response reports `fit_checks` on its analysis scale and
uses only fitted units. A design point is one tuple of factor levels, with block
modeled separately. See the [reference calculations](../evidence/2026-12-05-effects-reference.md).

- **Pure error.** `SS_PE` is the residual sum of squares of the additive block and
  one mean per distinct fitted design point. Its degrees of freedom `df_PE` are
  the number of fitted units minus that model's rank. The read gives
  `no_repeated_design_points` when each point has one unit, `no_pure_error_df` when
  blocks consume the remaining degrees of freedom, and `zero_pure_error` when
  the residual is [numerically zero](#a-residual-of-zero).
- **Lack of fit.** `SS_LOF = RSS − SS_PE`, where `RSS` comes from the fitted
  residuals. Its degrees of freedom are `ν − df_PE`, where `ν` is the fitted
  model's residual degrees of freedom. When that difference is zero, the read
  gives `no_lack_of_fit_df`. Otherwise it tests `F = MS_LOF / MS_PE` when pure
  error is available. The denominator degrees of freedom are `df_PE`.
- **Curvature.** The test requires a fitted center and exactly two non-center
  levels per numeric factor. Each non-center design point has its own mean.
  The reduced model predicts the center from the equal-weight mean of the distinct
  non-center points in its categorical combination. Both models adjust for blocks.
  The extra sum of squares from adding the center indicator is tested against pure
  error with `F(1, df_PE)`. The read gives `curvature_not_applicable` outside these
  designs and `curvature_not_estimable` when the indicator adds no rank to the
  corner basis or selected model, or the adjusted contrast is not orthogonal to the
  block, main-effect, and two-factor columns within relative tolerance `10⁻⁹`.

The checks give sum of squares and degrees of freedom wherever defined. An unavailable
test gives a reason and null `F` and `p`. Lack of fit and curvature inherit pure error's
reason when their own degrees of freedom and contrast permit a test. The fit's
`warnings` include `lack_of_fit_resolved` and `curvature_resolved` when the respective
test's `p` is below the fit's pinned test level.

**Type II term tests.** The Effects table labels the test statistic `F (Type II)`.
For each term, the fit gives its sum of squares, degrees of freedom, `F` and `p`.
Each row compares the model holding every term that does not contain this one, with
and without this term. Type II sums of squares follow [Langsrud (2003)](https://doi.org/10.1023/A:1023260610025).
Effects compares terms by monomial divisibility. A divides both A² and A × B.
A² does not divide A × B.

| Term | With | Without |
| --- | --- | --- |
| Block | the full model | the full model without the block |
| Factor A | every term not containing A, plus A | every term not containing A |
| A × B | the full model | the full model without A × B |
| A² | the full model | the full model without A² |

`F` is the term's mean square over the full model's residual mean square, and `p` is from
`F(term df, residual df)`. In a balanced design these rows are the textbook analysis of
variance table. In an unbalanced design they do not add up to the total sum of squares.
The row of an interaction is its nested test, reported with `F`, both degrees of freedom
and `p` beside the intervals.

**Cell means.** Every combination of the categorical factors' levels, with the number of
fitted units in it, the model's estimate averaged with equal weight over the blocks and
planned levels of the numeric factors, and its pointwise interval. A fit with only numeric
factors has one overall cell with an empty level list. On the analysis scale the interval is the estimate plus or minus the critical
value times the standard error. When no fitted unit sits in a cell, it is an extrapolation
from the fitted terms, with `run: false` in the read and “Predicted, not run” in the tab.

**Interaction means.** For every pair of factors, the model estimates the mean at
each pair of planned levels, averaging the other factors and blocks with equal weight.
The read reports a pointwise interval and the number of fitted units at those two
levels. A pair with no fitted unit has `run: false`. When the pair is exactly the set
of categorical-coded factors, the tab uses the existing cell means. The read supplies
the remaining pairs in `interaction_means`.

**Margins.** For each level of the block and of each factor, its estimated marginal mean:
the model's estimate averaged over a grid of every block and every level of every other
factor, each grid point weighted equally, however many units sit at it. A cell with many
units counts no more than a cell with one. In a balanced design the margin is the raw
marginal mean; in an unbalanced design it is not.

**Effects.** A factor comparison uses its fitted margins. Pairwise contrasts report
an interval, detection threshold, detectable effect, and detection call. Interactions
report their nested test, including in a 2 × 2 design. Blocks keep pointwise contrasts
with the first block.

The comparison family follows the question for each factor, as specified by
[decision D7](https://github.com/sophieships/fermplot/issues/333).

- A declared control gives Dunnett comparisons of each other level with the control.
  Every active unit with the control role must declare the same planned level for
  that factor, and the level must be in the fitted model's design.
- Maximizing or minimizing with neither a declared control nor response limits gives
  Hsu's comparison with the best.
- Maximizing or minimizing without a declared control and with
  [limits in the analysis plan](analysis-plan.md#labels-and-declarations) gives
  Tukey–Kramer all-pairs comparisons over every level.
- Other questions give Tukey–Kramer all-pairs comparisons.

A family with one contrast uses a pointwise interval.

For a response that maximizes or minimizes, `best_levels` gives the level with the
highest or lowest fitted margin among levels with a fitted unit for each factor.
The Hsu family gives one row per level and uses the observed best level's row to
answer the optimizing question.
In an all-pairs family, contrasts with the observed best level put it first. Other
pairs put the later level in design order first.

When a factor has a control and an optimizing objective, the Dunnett lead compares
the observed best level with the control, or the runner-up when the control is best.
If the control is neither the best nor the runner-up, the read also
reports the best-versus-runner-up contrast using the Tukey–Kramer all-pairs critical
value. The saved primary question selects the leading row, with the other row marked
secondary. The separate best-versus-runner-up row leads when no question is saved.
If the control is the best or the runner-up, their Dunnett comparison leads and the
read shows the pair once. The read marks the pairwise comparison between the
observed best level and runner-up with `best_vs_runner_up`.

The block is additive, so its effect is one number for the whole design. With two blocks
and two factors, where every cell has its own mean, it is the average of the cells'
differences between the blocks, each cell weighted by `n₁n₂ / (n₁ + n₂)` for the units it
holds in the two blocks. Where the blocks differ by more in one cell than in another, the
effect is that weighted average and not the difference in any one cell.

**Coding and design points.** The fit reports each factor's coding. Numeric coding includes
the center and half-range as decimal strings and the planned unit symbol, or null for a
dimensionless factor. Each admitted design point has a unit ID, a block, planned and
coded coordinates in factor order, and its center point designation. Numeric coded
coordinates are numbers and categorical coordinates are their level text. Points
include units with missing responses. The fit also lists the planned unit of every
declared numeric factor in `numeric_factor_units`, regardless of coding.

**Units.** The units used, each with its response on the analysis scale, the number of
values averaged and its internally standardized residual; and the units left out and
why. The internally standardized residual is
`e / (s √(1 − h))`, with `h` the unit's leverage. It is absent for a unit whose leverage
is one (within 10⁻⁹), because such a unit alone fixes a term's estimate and its residual
is zero by construction.

**Outlier test.** For a unit with an internally standardized residual `r`, the
residual sum of squares after leaving it out is
`RSS − e² / (1 − h) = s²(ν − r²)`, where `ν` is the full fit's residual degrees of freedom.
By [A residual of zero](#a-residual-of-zero), the leave-one-out sum of squares is zero
when it is at most `(n − 1) × floor²`. Here `n` is the number of fitted units and
`floor` is 10⁻¹² times the root mean square of the full fit's responses. If the
leave-one-out sum of squares is zero for any unit with a defined residual, the test is
unavailable.

Otherwise the externally studentized residual is `t = r √((ν − 1) / (ν − r²))`.
The two-sided `p` comes from Student's `t` distribution with `ν − 1` degrees of freedom.
The read gives the unit with the largest absolute `t`, its signed `t`, the test degrees
of freedom, `p`, and the Bonferroni-adjusted `p`, `min(1, m × p)`. Here `m` counts
only fitted units with a defined residual. The read gives the significance level used
for the intervals and flags the unit when its adjusted `p` is below that level.
A flagged unit stays in the fit.

The read gives a reason when the test is unavailable. It checks for fewer than two
residual degrees of freedom (`insufficient_residual_df`), a zero residual sum of squares
(`zero_residual_sum_of_squares`), a zero leave-one-out sum of squares for any unit with
a defined residual (`exact_fit_without_one_unit`), then no unit with a defined residual
(`no_defined_residuals`).

## Detection and power

Each fit reports its pinned `test_level` and `power`. Its `comparison_family` is
`by_factor`. Each contrast gives its `adjustment`. The interval uses the fitted contrast
standard error and the fit's residual degrees of freedom.

- **Dunnett-adjusted.** The critical value is the two-sided maximum absolute `t` quantile
  for the contrasts with the control. When the fitted off-diagonal correlations are products
  of signed loadings to within 10⁻¹⁰, and every loading has magnitude below 1 − 10⁻¹²,
  fixed quadrature integrates over the shared normal variate and the residual chi scale.
  This includes common-control comparisons in a one-way fit of independent group means
  with equal or unequal group sizes.
  [Dunnett (1955), “A multiple comparison procedure for comparing several treatments
  with a control,” *Journal of the American Statistical Association*
  50(272):1096–1121.](https://doi.org/10.1080/01621459.1955.10501294)
  Collinear contrasts use a univariate `t` quantile. The remaining families use seeded
  multivariate `t` integration through seven contrasts when full rank. For more than
  seven contrasts, simulation is faster. The fallback treats a correlation matrix
  as singular when its smallest eigenvalue is at most 10⁻¹² of its largest, as for the
  five levels of each factor in a two-factor central composite.
  For singular or wider families, the critical value is the quantile of the maximum
  statistic over 2¹⁸ scrambled Sobol draws (seed 0) on the eigen-directions above that bound.
  [Edwards and Berry (1987), *Biometrics* 43:913–928.](https://doi.org/10.2307/2531545)
- **Tukey–Kramer-adjusted.** The critical value is the studentized range quantile for
  the number of levels, divided by `√2`. Each pair uses its own model standard error.
  The range adjustment is approximate for correlated margins. [Kramer (1956),
  *Biometrics* 12:307–310.](https://doi.org/10.2307/3001469)
- **Pointwise.** Block contrasts, families of one contrast, and exact-fit pairwise
  contrasts use the two-sided Student's `t` critical value.

The detection threshold (`resolution_threshold`) is the critical value times the effect's
standard error. The test calls an effect **Detected** when the absolute estimate on the
analysis scale exceeds that threshold. Otherwise the call is **Not detected**. The test
calls a term **Detected** when its `p` is below the test level.

The `detectable_effect` is `δ` times the effect's standard error, where `δ` is the
noncentrality for which the two tails of the noncentral `t` outside the critical
values for the adjustment sum to the pinned power. The standard error uses the experiment's fitted residual
standard deviation. The Effects table labels the detectable effect as an estimate at
the noise this experiment measured. Using this estimate for planning can bias the power
calculation for a new experiment.

### Comparison with the best

Hsu's constrained interval for level `i` estimates `μᵢ − maxⱼ≠ᵢ μⱼ` on a maximizing
response. Let `Δᵢⱼ` be the fitted difference and `SEᵢⱼ` its standard error. The critical
value `cᵢ` is the one-sided Dunnett quantile with `i` as control, from the fit's residual
degrees of freedom and contrast correlation matrix. Collinear and product-form families
use the same univariate or quadrature calculation as the two-sided case.
[Dunnett (1955), *Journal of the American Statistical Association*
50(272):1096–1121.](https://doi.org/10.1080/01621459.1955.10501294)
Through eight levels, remaining controls use the one-sided form of the same seeded
integration or singular-matrix simulation as Dunnett, when those families fit within the
response's own 3,600 units. Otherwise, and above eight levels, the remaining controls use
one shared simulation per factor. The choice depends only on the response, never on
what other responses in the read have used. Draw the standardized level means on the
eigen-directions of their correlation matrix above 10⁻¹² of the largest eigenvalue.
Use 2¹⁸ scrambled Sobol draws (seed 0), with the same residual chi scale for all controls
within a draw. For each control, the quantile is over the maximum of the standardized
contrasts with that control. The simulation processes draws in chunks and retains only
the upper order statistics needed for each quantile. The simulation has Monte Carlo
error, with an absolute tolerance of 0.004 on critical values in the unbalanced blocked
reference checks. [Edwards and Berry (1987), *Biometrics* 43:913–928.](https://doi.org/10.2307/2531545)
The upper endpoint `Uᵢ` is `max(0, minⱼ≠ᵢ(Δᵢⱼ + cᵢ SEᵢⱼ))`. Let `G`
hold the levels with positive upper endpoints. The lower endpoint is
`min(0, minⱼ∈G, j≠ᵢ(Δᵢⱼ − cⱼ SEᵢⱼ))`, with zero when that minimum has no terms.
Exact ties at the best in a zero-residual fit stay in `G`.

The endpoints determine the call for a maximizing response.

- **The best** when only the lower endpoint is zero. This level's mean is at least
  as high as every other level's mean.
- **Not the best** when only the upper endpoint is zero. Some other level's mean
  is at least as high as this level's mean.
- **Could be the best** otherwise. Neither assertion is shown.

A minimizing response uses the same calculation on negated margins, then negates
and swaps the endpoints to report `μᵢ − minⱼ≠ᵢ μⱼ`. The calls compare means in
the minimizing direction. The point estimate compares the level with its best fitted
competitor, which the row names as `reference`. Hsu rows carry `best_call`. Their
`resolved` flag is true for **The best** and **Not the best**. The detection threshold
and detectable effect are null because each interval uses several contrasts.

[Hsu (1984), “Constrained simultaneous confidence intervals for multiple comparisons
with the best,” *Annals of Statistics* 12:1136–1144](https://doi.org/10.1214/aos/1176346732)
derives the constrained intervals. [Hsu, *Multiple Comparisons: Theory and Methods*,
chapter 4 (Chapman & Hall, 1996)](https://doi.org/10.1201/b15074) describes their
construction and interpretation. [Edwards and Hsu (1983), *Journal of the American
Statistical Association* 78:965–971](https://doi.org/10.1080/01621459.1983.10477047)
develops simultaneous bounds from comparisons with each level as control.

The comparison budget is 3,600 units per response, calibrated to keep measured
workloads under about three seconds per response on the development machine.
There is no comparison cap per read. Each response charges each distinct family
once. A family is a set of loadings or a matrix digest, a Tukey–Kramer level count,
or a shared Hsu simulation, each with its residual degrees of freedom, test level,
and sidedness. A response whose families exceed its budget returns
`comparison_family_too_large` before computing comparison critical values.
Cache hits carry the same charge as cold calculations. The read retains the
values it has used for reuse across its responses.

Product-form charges scale with the number of distinct loadings times the number of
normal quadrature panels, doubled for two-sided comparisons and again below five
residual degrees of freedom. The charge is four plus that work divided by six, rounded
up. Each collinear or empty family costs one unit. A full-rank seeded integration costs
`250 + 28d` and a single simulation costs `256 + d × rank`, where `d` is the number of
nonzero contrasts. A shared Hsu simulation costs `256 + k²` for `k` levels, in addition
to any product-form controls. A Tukey–Kramer range quantile costs 400 units.
The charges reflect measured cold calculation times, including the fixed draw count for
simulation and the extra normal panels for steep loadings.

## The log scale

Cell means and margins are back-transformed: the exponential of a mean of logarithms, a
geometric mean, not an arithmetic one. Effects are ratios, the exponential of the
difference, and their intervals are the exponentials of its bounds. The read also
exponentiates the detection threshold and detectable effect. The test detects a ratio
above the threshold or below its reciprocal. The neutral endpoint for a Hsu interval
is one. The residual figures are in natural-log units.

## Predictions and supported region

An ordinary least squares Effects fit exposes a predictor for its response, and
the read reports its `supported_region` with coded numeric ranges, fitted categorical
combinations, and `max_leverage`. An exploratory Lenth fit has no predictor.

A setting gives one planned level or coded numeric value per factor. The estimate
weights each block equally, following the same marginal mean convention as the
Effects margins. When the scientist names a block, the estimate is for that block.
[Searle, Speed, and Milliken (1980), *The American Statistician* 34:216–221](https://doi.org/10.1080/00031305.1980.10483031).

Let `x` be the row used for the estimate, `X` the fitted design matrix, and
`h = x (XᵀX)⁻¹ xᵀ` the setting's leverage. With residual standard deviation `s`,
the confidence interval uses standard error `s √h`. The two-sided prediction
interval for the mean of `m` independent new units uses `s √(h + 1/m)`.
Both use the two-tailed Student's `t` critical value at the fitted test level and
residual degrees of freedom. The one-sided bounds use the one-tail critical value
and `s √(h + 1)` for one new unit. With the version 1 convention, each interval
and each one-sided bound is at 95%. For a log response, the estimate and every
endpoint are exponentiated. The mean of `m` confirmation units on the log scale
therefore reports as a geometric mean. For a unit that groups several runs, the
prediction is for the grouped unit.
[Montgomery, Peck, and Vining, *Introduction to Linear Regression Analysis*, chapter 3](https://www.wiley.com/en-us/introduction-to-linear-regression-analysis-6th-edition-p-9781119578758).
[Montgomery, *Design and Analysis of Experiments*, chapter 10](https://www.wiley.com/en-us/design-and-analysis-of-experiments-10th-edition-p-9781119492443).

Each prediction gives a support result using only units that supplied the fitted
response. The numeric ranges are the lowest and highest fitted levels, including
axial levels. Categorical combinations must occur among the fitted units. A setting
outside a numeric range or with a missing categorical combination names the
affected factors. Inside those ranges and combinations, a setting is supported when
`h ≤ h_max × (1 + 10⁻⁹)`, where `h_max` is the largest fitted unit leverage. A setting
above that bound reports hidden extrapolation with `h` and `h_max`. A supported
setting is tested if a fitted unit has the same categorical levels and each numeric
coordinate is within `10⁻⁹` coded units. Otherwise it reports “Within tested ranges.
Combination untested.” This same support rule constrains the search for a predicted
optimum. [Montgomery, Peck, and Vining, section 3.9](https://www.wiley.com/en-us/introduction-to-linear-regression-analysis-6th-edition-p-9781119578758).

Canonical analysis of a quadratic classifies the stationary point by the
eigenvalues of the second-order coefficient matrix.
[NIST/SEMATECH e-Handbook of Statistical Methods, Technical Appendix 5D](https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm).

The canonical analysis and optimum search use the same numerical rank rule.
A surface is a ridge when its largest curvature eigenvalue magnitude is at most
`10⁻⁹` times the largest coefficient magnitude among terms with a numeric factor.
Those terms include numeric main effects, squares and interactions with numeric
or categorical factors. The relative scale uses only terms that vary along a
numeric axis. A surface is also a ridge when any curvature eigenvalue magnitude
is at most `10⁻⁹` times the largest eigenvalue magnitude or at most the rounding
floor in [A residual of zero](#a-residual-of-zero). The floor accounts for
roundoff left in the curvature when fitting responses with a large offset.
The absolute eigenvalues of a symmetric matrix are its singular values.
[Golub and Van Loan, *Matrix Computations*, fourth edition, section 5.4.1](https://epubs.siam.org/doi/book/10.1137/1.9781421407944).

For a full-quadratic fit of a maximizing or minimizing response, the search
optimizes the equal-weight block prediction over the response's fitted numeric
ranges, subject to its leverage bound, for each fitted categorical combination.
SciPy's SLSQP starts from each distinct fitted setting in the combination, the
center of the tested box, and the stationary point when the surface has full
numerical rank and the point is supported. The solver and the tie rule omit the
constant term and divide the linear coefficients and curvature matrix entries by
their largest magnitude in the cell. A zero objective stays zero.
The search checks feasibility again before choosing a setting. It treats objective
values within `10⁻⁹ × max(1, |best|)` of the best scaled value as equivalent and
picks the lexicographically smallest of them in coded factor order, comparing
coordinates within `10⁻⁶` coded units, the precision SLSQP reaches here. The result gives coded and natural
settings, the pointwise prediction and its support, and whether the setting is
on the leverage boundary or a box face. The label “Run design point” requires the
same fitted-unit match as tested prediction support. The read reports each searched
setting as a candidate for confirmation. By default it reports the limit verdicts at
that setting.
[Myers, Montgomery, and Anderson-Cook, *Response Surface Methodology*, chapter 6](https://www.wiley.com/en-us/response-surface-methodology-process-and-product-optimization-using-designed-experiments-4th-edition-p-9781118916018).
[Kraft (1988), *A Software Package for Sequential Quadratic Programming*, DFVLR-FB 88-28](https://docs.scipy.org/doc/scipy/reference/optimize.minimize-slsqp.html).

A limit verdict carries the bounds for one new unit from the prediction shown.
An upper limit passes when the one-sided upper bound is below it and fails when
the one-sided lower bound is at or above it. A lower limit passes when the lower
bound is above it and fails when the upper bound is at or below it. A range passes
when both ends of the two-sided prediction interval are strictly inside. It fails
when the upper end is at or below the low limit or the lower end is at or above the
high limit. Every other verdict is unknown. At a candidate setting, each active
response with a declared limit uses its own fitted model and support. An unsupported
prediction carries its support warning. An unavailable prediction gives an unknown
verdict and the reason. With `constrain_candidates`, the same SLSQP search requires
each active limited response to support the setting and to pass. It keeps each
prediction bound at least 10⁻⁹ × max(1, |limit|) inside its declared limit, with a
feasibility tolerance of 10⁻¹² on that relative margin. If it finds no feasible setting
in a categorical combination, it reports no candidate there.
If a constrained search has no candidate, it names the limited responses that
could not be fitted or whose limits could not be met together within the tested region.

The block warning applies when the largest difference between block margins on the
analysis scale exceeds `s`. It gives the difference in response units for a raw
response or the ratio `exp(high − low)` for a log response, using the highest and
lowest log margins. It also gives the analysis-scale difference as a multiple of `s`.
The read reports `blocks_differ` and its amount. A null multiple denotes an infinite
multiple when `s` is zero and the margins differ. The prediction
interval uses the fitted residual variation. The
[prediction reference cases](../evidence/2026-12-07-effects-reference-predictions.md)
include a lost corner, unequal block sizes, and the mean of three confirmation runs.

## Prediction at a named setting

`GET /api/experiments/{experiment_id}/effects/prediction` uses the current Effects fit
and pinned plan for one active `response_id`. The Effects read's `factor_ids` maps fit
factor names to their IDs. Send one repeated `setting=<factor_id>:<value>` per fitted
factor. The first colon separates the ID from the value. A numeric-coded factor takes
a finite decimal in its planned units. A categorical-coded factor takes an exact
designed level. An optional `block` names a block used in the fit. Omit it for
“Average of blocks.”

The read gives the natural and coded coordinates, support classification and message,
estimate, confidence interval, two-sided prediction interval and one-sided bounds
for one new run, the block used, and any material block spread. It reports the
selected response's own plan limit verdict and the bounds used to judge it. The
confidence level comes from the fit's pinned convention. The response carries the
same inputs digest as the Effects read for that response, independent of the setting.
When Effects cannot predict, the read returns `200` with a null prediction and the
same reason as a confirmation candidate's unavailable limit verdict. A plan limit then
has verdict `unknown` and null bounds.

For a fitted response, a missing, duplicate, malformed, or unused factor ID gives
`422 setting_incomplete`. An undesigned categorical value gives `422 level_not_designed`
and a block absent from the fit gives `422 block_unknown`. A numeric value that cannot
be represented as a finite coded decimal gives `422 invalid_numeric_setting`. A
prediction beyond the numeric range of the calculation gives
`422 prediction_out_of_bounds`. The read requires workspace viewer access and returns
`404 not_found` for an experiment or response outside that scope. It uses the Effects
read's rate limit and private, no-store cache policy.

The live Effects tab shows “Predict at a setting” for each response with a predictor.
The form takes factor values and an optional block and shows the estimate, prediction
interval, support message, and any plan limit verdict or block warning.

## Confirmation runs

Treatment and control runs with design role `validation` stay out of the fit.
For each ordinary least squares fit, `confirmations` groups those runs with complete
planned settings with the same factor units, identical categorical levels, and numeric
coordinates within `10⁻⁹` coded units of the group's first setting in run ID order.
When a condition's unit differs from the fit's unit for that factor, the read keeps
its exact natural level and omits its coded coordinate. The group has no prediction.
The prediction uses the common declared block when it contributed to the fit.
Otherwise it uses the equal-weight block average.

Each group reports its natural and coded setting, block, estimate, support with
leverage, and the two-sided prediction interval for the mean of the observed
independent units at the fitted test level. The interval uses `1/n` for `n` independent
units with current values, as in [the prediction method above](#predictions-and-supported-region).
The read reports the number of runs with current values (`m`) and the number of
independent units (`units`). An `independent` declaration contributes one unit. A
`grouped` declaration with a preparation name contributes one unit across all its
runs, averaged on the analysis scale. It must have the same block label, exact
planned setting, and factor units across its runs. The preparation name must be
absent from the fitted units. When a declaration is missing or a preparation is inconsistent, the
independent unit count and mean are null. The read flags grouped units in the fit or
comparison so the interval is read in units when a unit can represent several runs.

The read reports the observed mean on the response scale and whether it is inside
the interval, including its endpoints. A nonpositive current value on a log response
leaves the mean and comparison null. If the interval is unavailable, the comparison
is null and the group reports a `reason`:

- `factor_units_differ` when a planned condition uses a different factor unit.
- `level_not_designed` when a categorical level is absent from the model.
- `undeclared_replicates` when a run lacks an independent declaration or a named preparation.
- `replicate_group_inconsistent` when a preparation spans settings or blocks or shares
  a name with a fitted preparation.
- `prediction_out_of_bounds` when the prediction or its interval exceeds the numeric
  range. The estimate and support remain available when only the interval overflows.
- `no_current_values` when every observation is stale or missing. The group has no mean.

With an interval, `reason` is null.
Each run reports its current observed value and its result against the response's
plan limit, with equality at either bound passing. Stale and missing values are
null and their limit result is `unknown`.

The Effects tab lists these comparisons, support warnings, and unavailable interval
reasons under “Confirmation runs.” Stored reads include the confirmation evidence.

## A residual of zero

Arithmetic leaves rounding error where the model reproduces the data, and a ratio of two
such errors is not a test statistic. So a sum of squares whose root mean square is at
most 10⁻¹² of the responses' root mean square is zero, and an estimate that small is zero:
the residual, a term's sum of squares, an effect.

When the residual sum of squares is zero, pointwise and pairwise intervals have zero
width. Hsu intervals still include the neutral endpoint. For pairwise contrasts the
detection threshold and detectable effect are zero, or one on the log scale. A term with a non-zero sum of
squares then has `F` infinite and `p` zero, a term with a zero sum of squares has `F` zero
and `p` one, and no unit has a standardised residual. The experiment read reports every term's
`F` as null then.

## Refusals

Checked in this order, each a closed code with the unit or the term and levels that
decided it. Model refusals apply to the terms selected from the design.

| Code | When |
| --- | --- |
| `undeclared_replicates` | a unit's replicate structure is undeclared |
| `interaction_not_estimable` | the requested two-factor model cannot fit an interaction on the design's units |
| `non_finite_response` | a unit has a NaN or infinite value |
| `non_positive_response` | on the log scale, a unit has a value at or below zero |
| `single_level_factor` | a factor has fewer than two designed levels |
| `empty_cell` | No fitted unit is present at a block or categorical factor level, or at a pair of categorical factor levels required by the full model. For a block the factors are empty and the level is the block label |
| `no_residual_degrees_of_freedom` | units used do not exceed the model's columns and the fit does not qualify for [exploratory screening](#saturated-two-level-designs) |
| `rank_deficient` | the first term, in model order, whose columns depend on earlier ones, such as a factor confounded with the block |
| `comparison_family_too_large` | the response's comparison families exceed its budget |

A call with no factor, a factor named twice, a repeated unit id, a unit without exactly
one level per factor, a nonnumeric value or a nontext level raises `ValueError`.

## The experiment read

`GET /api/experiments/{experiment_id}/effects` fits the model to every active response of
the experiment, or to the `response_ids` given, each on its declared scale. This read
and the prediction read (`/effects/prediction`) load their inputs in a scientific read
snapshot and close it before fitting. The read
requires workspace viewer access and answers `no-store`. An experiment or response outside
the active workspace is a `404`. A cohort that cannot be read whole is a `409` and a result
over the prepared payload bound a `413`, as for the summary. The result carries the experiment's
`record_revision` and `context_revision`, the model version, the number of active
responses and one entry per fitted response: `fitted` with the fit, `refused` with the
refusal, or `withheld` with its reason.

Before predicting cell and interaction means for a fit, the read checks the total
number of cells and contrasts against a shared budget. The budget is the
5 MiB prepared-payload limit divided by the minimum JSON size of a cell, rounded down.
Each fitted response uses part of the budget. A grid that exceeds the remaining budget
refuses the read as `413 prepared_payload_too_large`. The complete serialized response
must also fit within 5 MiB.

**The scale.** Each response's `analysis_scale` on `experiment_response_definitions` is
`raw` unless the response upsert that creates it declares `log`. It cannot change
afterwards: an upsert that sends a different scale for an existing response is refused
whole as `422 design_validation_failed` with the error code `response_scale_immutable` at
`/responses/{index}/analysis_scale`. The scale is not part of the scientific spec, so
declaring it creates no spec version and stales no retained result. The response list
returns it, and the read fits, reports and digests each response on it.

**Factors.** The experiment's factors that are not retired, in position order, under their
current names. A unit's level is its planned value; a numeric value is written in its
shortest decimal form, so `0.50` and `0.5` are one level. The factor's kind comes from
its declaration. Effects identifies a planned level by its factor, exact numeric or
categorical value, unit, and dimensionless flag. The [matrix treatment identity](scientific-response-jobs.md#prepared-matrix)
also includes the pinned factor version. Effects keeps levels comparable after a rename
or after an addition to a factor's categorical levels. The read refuses as
`factor_units_differ` for mixed units and names the factor and unit symbols. A null
numeric unit denotes a dimensionless level. The fit uses planned values.

**Runs to units.** The read takes the experiment's home runs; reference runs are not in that
cohort, so none is ever a unit. A home run that is not a unit is counted under one reason:
`archived`, `unplanned`, `blank` or `unclassified`, as in the summary, or `validation`
when its design role is validation. fermPlot puts every other run into a unit by the
replicate kind of its design unit. The scientist declares `independent` when the run
shares no preparation with another run of the experiment. The scientist declares `grouped`
when the run shares one, for example one seed culture, and gives the design units of
those runs the same replicate group.

- `independent`: the design unit is one unit with its run's value.
- `grouped` with a replicate group: fermPlot combines the design units that share the
  group into one unit. Its id is the smallest of their ids. Its values are the values of
  their runs. The design units must have the same block and the same planned levels;
  otherwise fermPlot refuses to fit every response, with `replicate_group_inconsistent`
  and the name of the first such group.
- `unspecified`, or `grouped` without a group: the replicate kind is not declared.
  fermPlot refuses to fit every response, with `undeclared_replicates` and the name of
  the first such run.

The block is the design unit's block label. A unit missing a planned level of an active
factor is left out, its runs counted as `levels_missing`. A unit made up entirely of center
points stays in when each of its categorical levels occurs in a unit that includes
a non-center design point. Otherwise the read counts its runs as
`centre_point_off_grid`. A numeric level can occur exclusively in center runs. The read supplies
every other eligible unit with complete planned levels to the model. Cohort exclusions
count runs. The `unexecuted` exclusion counts active treatment and control design units
awaiting execution. They declare their planned blocks and levels and supply no response
value. When the response cells are current and at least one unit has a value, the read
refuses as `empty_cell` if a unit awaiting execution declares a block, level, or
combination of levels with no fitted unit, for any model.

The model derives levels from every admitted unit, including units without a response.
It requires at least one fitted unit in each block and at each categorical level.
Both interaction models also require a fitted unit for each combination of levels of
every two categorical factors. Numeric columns and any interactions that include them
are checked for rank and residual degrees of freedom.

**Values.** A unit's values are its runs' retained values of the response. A current
cell in an admitted unit withholds the response as `censored_response` when the
balance result has censoring bounds or a selected censored observation could change
the scalar. A measured maximum (`max:v1`) is exact when there are no right-censored
observations and every left-censored limit is at or below it. A measured minimum
(`min:v1`) is exact when there are no left-censored observations and every
right-censored limit is at or above it. A missing measured extremum or an unconvertible
selected limit withholds the fit. Every other scalar method withholds the fit when any
censored observation passes the response's quality and window selection, including
the event tolerance for `event_value:v1`. This follows the order-statistic rule for
nondetects in D. R. Helsel (2005), *Nondetects and Data Analysis: Statistics for
Censored Environmental Data*, Wiley.
`exclusions.censored_response` counts affected units once each. A stale, uncomputed,
or unreadable cell in an admitted unit withholds that response's entire fit as
`responses_not_current`. Fitting a subset could change the balance of the design.
`not_current` lists each blocking run once, with its ID, name, freshness, freshness
reasons, and refresh status from the results matrix. The status is null when the cell
has no refresh projection. Other responses use their own cells. A current outcome
without a value is a missing value, so a unit with no value is `missing_response`.
When no current cell has a value, the response is withheld as `no_current_values`.
`not_current` is empty for every other outcome.

**Order.** Without an analysis plan revision, every response is refused as
`analysis_plan_missing`. With a plan, the read checks `replicate_group_inconsistent`
first and `factor_units_differ` second. It checks for active factors (`no_factors`),
declared replicate kinds (`undeclared_replicates`), then whether the design can support
explicitly requested interactions. For each response it checks
`censored_response`, `responses_not_current`, and `no_current_values`, followed by
uncovered unexecuted settings, before fitting. When an unexecuted unit declares a
setting, the read checks its coverage before returning a refusal for the requested interaction.

**Choices.** Each response names the current analysis plan revision and its pinned
convention version, including when the fit is refused or withheld. The choices cover the
applicable rules and settings marked `effects_read` in the [register](analysis-choices.md).
Test level and power cite the pinned convention. The model choice records the selected
terms and cites the design rule or the revision that set `effects_model`. Default methods
cite their rules and the facts the read can name. The comparison rule cites the declared
control levels. The design levels follow the coefficient reference level rule's order.
Raw scale cites the default rule. Log scale cites the change that created the response
and carries `non_default: true`. The fit also reports the test level it used. Fits
with residual degrees of freedom also report power.
A response without a plan has null versions and omits the convention choice. It retains
its exclusions and the available design facts.
The prediction interval, supported region, optimum search, and limit verdict each
have a rule in the register and are recorded when applicable.

**Inputs digest.** Each response carries the canonical digest (`ARTIFACT_V1`) of the
model version, analysis plan revision, convention version, the primary and fitted response
objectives, declared control levels, scale,
each active factor's ID, latest version, and planned unit symbol, followed by the units in ID order.
For each unit the digest includes its ID, block, center status, whether its replicate
structure is declared, and its levels by factor ID. For each run it includes the
cell's retained result ID, freshness and sorted freshness reasons from the results matrix. A recomputed result, a changed level, factor
version or replicate declaration, a cell that goes stale, or a new model, plan or
convention version changes it. Run order and unit labels are outside the digest. The digest
is null when the plan is missing, a replicate group forms no unit, or planned units conflict.
When the experiment has eligible validation runs, the digest also includes each one's
identity, unit, block, replicate declaration, planned levels with their factor unit IDs
and response cell evidence, and the preparation names of the fitted units.
[Effects captures](study-planning.md#effects-captures) retain the digest and payload.
[Plan revisions](analysis-plan.md#labels-and-declarations) and
[completion](study-planning.md#effects-captures) fit after their read snapshot closes.
The write command reloads the inputs, checks the digest of the full load, and refuses
changed inputs with `inputs_changed`.
Candidates that use other responses' limits also include those responses' input
digests. A response filter still loads the limited responses needed for its
candidates. Version 17 adds the candidates, support, and block spread to the stored
read. Version 15 and 16 captures retain their original contents.
Version 21 includes units awaiting execution in the read's design.
Version 22 withholds fits where censoring could change a response value.
Version 23 applies the comparison budget per response.
Version 24 admits measured extrema that selected censored observations cannot change.
Version 25 adds opt-in candidate constraints and the fitted curve or surface for full
quadratics on one or two numeric factors.
The frontend caches the live read by experiment revision.

**Names.** Each response carries its `output_unit` as the summary reports it: the output
unit of its first eligible value, null when the output has no unit or no value is eligible.
Wherever the read names a unit by `unit_id`, in the fit's units, left-out units, outlier
test and the refusal, it also carries `unit_name`: the name of the run of the design
unit with that id, as the results matrix names the run.

**The tab.** The experiment's Effects tab shows each response's scale and the runs outside
the model. It lists each term with `F`, degrees of freedom, `p`, and the call, and each
effect with its interval, detection threshold, detectable effect, call, and factor coding.
For a full quadratic, it shows the square terms and the canonical analysis when available.
It displays searched settings under “Candidate for confirmation” with prediction
support and the bounds used for each verdict. The label “each limit at 95% for one
new run” identifies the scope of the verdicts.
It also shows cell means with intervals and fitted unit counts, the residual standard
deviation, the units left out, the outlier test, and the three fit checks with their warnings.
Tests that are unavailable give their reasons. The headings give the confidence level
and power. Each interval gives the adjustment used. If there is no fit, the tab shows
the refusal or why the fit is withheld.
For a withheld fit with blocking runs, it links each run and shows its freshness,
reasons, and available refresh status.
For a censored response, it shows the number of affected units.
Log-scale effects are shown as ratios.
The Choices disclosure shows the plan revision when available, along with choice
labels, values, and origins.
The Plots disclosure below each fit shows the fitted units by factor, with points at
the same level offset horizontally and center points marked. Declared numeric factors use
natural units and categorical factors use categories. The raw response plot uses the
analysis scale and labels log values as natural logs. Interaction plots draw a line
per level of the second factor and mark predictions for unrun combinations with
hollow points. Main-effect plots show the factor margins. Mean plots use the reported
pointwise intervals and show geometric means for log-scale fits. Plots start collapsed
when the read includes more than three responses.
For a full quadratic on one or two numeric factors, the API also samples the same
block-averaged fit on 25 equally spaced points per axis within the tested ranges.
The tab draws the fitted curve or a surface heatmap. Settings outside supported
leverage leave gaps in the plot.

## Evidence

`backend/tests/test_study_effects.py` holds the analytic cases: noiseless balanced,
unbalanced and three-factor designs that recover every planted effect, and noisy designs
whose numbers the test derives from balanced, one-way and two-level formulas.
`backend/tests/test_study_effects_oracle.py` is the external oracle: it reproduces the
printed analysis-of-variance tables of three published experiments (Montgomery's battery
life, two factors without blocks; Montgomery's target detection, two factors in blocks;
Box, Hunter and Hunter's penicillin yield, one factor in blocks) and checks an unbalanced
blocked two-factor design against an independent fit in another coding. `backend/tests/test_study_effects_pilot.py` reproduces the alpha pilot
experiment's numbers in #2107 from its regenerated measurements, through the experiment read's unit
rule. `docs/evidence/2026-11-16-study-effects-calibration.md` measures how often the 95%
intervals cover a known truth and how often the test detects a term with no true effect,
on regenerated campaigns of the pilot's design with and without its planted effects;
`python -m scripts.study_calibration` from `backend/` repeats it.

`backend/tests/test_study_effects_reference.py` checks numeric and categorical two-level
models against independent coefficient, standard error, and interval calculations,
including designs with center runs and a missing response.
`backend/tests/test_study_effects_comparisons.py` checks the adjustments against independent
intervals, including Hsu intervals for equal and unequal group sizes. It also checks the
order of the comparisons for FP-510.
The [comparison calibration](../evidence/2026-12-07-effects-comparison-calibration.md)
reports family coverage and false calls for version 12. The
[Hsu calibration](../evidence/2026-12-07-effects-hsu-calibration.md) reports false calls
for version 14.

## Not covered

Unbalanced split plots fitted by REML, designs with more than two strata, prediction
to new random blocks, optimization across responses, model selection, outlier removal,
free-form regression, power-driven design, adjustment across factors, responses or terms,
covariates, a joint supported region, and interactions of three factors. Each response is fitted alone. The read reports the number
of active responses alongside the fits.
