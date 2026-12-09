# Effects models

Ordinary least squares on the unit responses with an intercept and these terms, in this
order for the terms selected:

1. the block, when the experiment has more than one;
2. each factor, with one centered linear column or treatment columns for its levels;
3. each two-factor interaction of the declared factors, in factor order;
4. the square of each numerically coded factor, in factor order.

The [analysis plan](analysis-plan.md) can select `main_effects` (block and factor terms),
`two_factor_interactions` (also interactions), or `full_quadratic` (also squares).
When the plan leaves `effects_model` unset, Effects uses the design suggestion.
The rule `effects_terms_suggested_from_design` version 5 uses the admitted design units.
The plan computes the suggestion with no model override.
It suggests `full_quadratic` for central composite and Box–Behnken designs when the
model has numeric terms, full column rank, and at least one residual degree of freedom.
The reason is `supports_full_quadratic`.

Definitive screening designs start with `main_effects`. Other designs start with
`main_effects` when the two-factor model lacks full rank or residual degrees of freedom.
Both suggestions have reason `screening_design`. The two-factor model's rank and
residual degrees of freedom also determine the separate `screening` flag.
The remaining designs start with `two_factor_interactions`. The reason is
`supports_two_factor_interactions`.

Effects suggests the model before it reads response values. If missing values make the
suggested quadratic inestimable for a response, Effects uses two-factor interactions
when the fitted units support them. Otherwise it uses main effects. A request
for `two_factor_interactions` on a screening design with interactions is refused unless the
planned design qualifies for [exploratory screening](study-effects.md#saturated-two-level-designs).
The refusal names the first interaction whose model prefix lacks rank or residual
degrees of freedom on the design's units. When the planned design qualifies for
exploratory screening, that same refusal applies if the response cannot be screened.
A response whose fitted units cannot support the selected model is refused.
Each fit reports `screening` based on the units that supplied
its response. Effects uses those units for omitted interaction aliases and keeps the
coding from the design. A single factor has no interaction. For a quadratic, residual
degrees of freedom are checked before rank. A rank refusal names the first dependent term
in model order, with a square represented by the factor twice. A two-level design with
center runs uses the model from the plan or its design suggestion and reports the
curvature test. In that design, a second square is dependent.

**Factor coding.** An [analysis plan](analysis-plan.md) can set a factor's coding to
`number` or `categories` for every response. A model that the chosen coding makes
unfittable returns its fit refusal. For unset factors, the default rule
`numeric_coding_from_design` version 2 codes declared numeric factors as numbers in
central composite, Box–Behnken, and definitive screening designs. It also codes declared
numeric factors as numbers when they have exactly two distinct non-center levels.
Multilevel dose series and complete 3 × 3 grids use categorical coding by default.
The 3 × 3 rule applies when a two-factor layout has the same settings as a face-centered
central composite design. Effects recognizes design shapes from planned quantitative
settings, including units without a run and units with an archived run.
Categorical factors use treatment columns against their reference level.
Effects does not recognize a central composite crossed with a numeric two-level factor.

For other declared numeric factors, Effects first checks the plan's model, or the
categorical model suggestion when the plan leaves the choice unset, using categorical
coding and the units that coding admits. If that model lacks rank, residual degrees of
freedom, or a required combination of levels, Effects also codes a numeric factor as
numbers when its non-center levels do not cross every level of another factor.

Numeric columns use `(x − center) / half-range`. In central composite designs, the
factorial levels set the center and half-range. The factorial points use codes ±1.
The axial points use codes ±α along their axis. Natural-unit predictions are invariant
under this change of scale. See Myers, Montgomery, and Anderson-Cook,
[*Response Surface Methodology*][rsm],
third edition, Chapter 7. In other designs, the smallest and largest admitted
planned levels set the center and half-range.

[rsm]: https://toc.library.ethz.ch/objects/pdf/e01_978-0-470-17446-3_01.pdf

Effects parses the planned level text and computes the coding in decimal before it
converts the code to binary64. Each interaction multiplies its parent terms' columns.
Margins and cell means average each square over the numeric levels.

Units are put in order of their ids before anything is computed, and the fit is a
Householder QR decomposition in binary64, so the same units in any order give the same
result to the bit on one platform.
Changes to authored codings enter the Effects inputs digest through the analysis
plan revision.

## Balanced split plots

An admitted unit's whole-plot label or a factor stratum in the plan selects split-plot
analysis. The plan marks every active factor as `whole_plot` or `sub_plot`, with at
least one of each. With valid factor strata, the read refuses with `split_plot_missing_unit`
if no admitted unit has a label or any admitted unit lacks one. A design with neither
labels nor declared strata uses the independent-units fit and read at model version 25.
Split plots use version 26. The input digest includes the factor strata and unit labels.

Each whole plot has one combination of whole-plot factor levels. Every combination
of those levels has the same number of whole plots. Each plot contains the same
complete factorial of sub-plot levels, with equal replication of each combination.
Every unit supplies a response. An unexecuted unit still declares its setting.
Split plots retain planned center units in the balance check.

The suggestion is `two_factor_interactions`. A declared `main_effects` model assumes
the omitted interactions are zero and pools their variation in the respective strata.
The fit supports categorical treatment terms and numerically coded linear terms on
the balanced grid. A declared `full_quadratic` model adds the square of each
numerically coded factor when the columns are estimable. Candidate search and named
prediction are unavailable. Their codes are `split_plot_candidate_search` and
`split_plot_prediction`. The independent-unit diagnostics for pure error, lack of
fit, curvature and outliers give the reason `split_plot`.

The fit projects residuals onto the whole-plot means and onto deviations within
whole plots. The whole-plot error sum of squares is the sum of squared plot mean
residuals times the number of units in each plot. Its degrees of freedom are the
number of plots minus the rank of the whole-plot model, including the intercept.
The sub-plot error uses the remaining residual sum of squares and degrees of
freedom. Terms containing only whole-plot factors have `error_stratum: whole_plot`.
All other terms have `error_stratum: sub_plot`. Each Type II F test divides the term
mean square by its stratum's mean square and uses that denominator's degrees of
freedom. Each pairwise factor contrast and equivalence test uses the covariance
and degrees of freedom for that factor's stratum. The read gives the contrast
standard error on the analysis scale. Intervals for fitted means with variance
from both strata use Satterthwaite degrees of freedom.

The method follows [Jones and Nachtsheim (2009), “Split-Plot Designs: What, Why,
and How,” *Journal of Quality Technology* 41(4):340–361][split-plots] and
Montgomery, *Design and Analysis of Experiments*, 8th edition (Wiley, 2012, ISBN
978-1-118-14692-7), Chapter 14.
See [Satterthwaite (1946)][satterthwaite] for the approximate degrees of freedom
for combined variance estimates.

[split-plots]: https://doi.org/10.1080/00224065.2009.11917790
[satterthwaite]: https://pubmed.ncbi.nlm.nih.gov/20287815/

The [reference design](https://github.com/sophieships/fermplot/issues/726) has two
whole plots per A level and one unit at each B level per plot. The Type II sums of
squares are 18 for A, 8 for B and 0.5 for A × B. Whole-plot error is 4.5 and
sub-plot error is 0.5, each with two degrees of freedom. The respective F statistics
are 8, 32 and 2. The A contrast is 3 with standard error 1.0607 and the B contrast
is 2 with standard error 0.3536. An independent-unit fit instead gives F statistics
of 14.4 for A and 6.4 for B, reversing both detection calls at 5%.

| Refusal | Declaration or design |
| --- | --- |
| `split_plot_whole_factor_varies` | A whole-plot factor varies within a whole plot. |
| `split_plot_unequal_size` | Planned whole plots have different unit counts. |
| `split_plot_missing_unit` | A unit lacks a label, setting or response, or a plot lacks a sub-plot combination. |
| `split_plot_factor_strata` | A stratum is empty or an active factor lacks a stratum. |
| `split_plot_with_blocks` | The design also models additive blocks. |
| `split_plot_unbalanced_treatments` | Whole-plot combinations are missing or unequally replicated, or sub-plot replication differs by combination. |
| `split_plot_no_error_df` | Either stratum has no error degrees of freedom. |
| `split_plot_quadratic_not_estimable` | The requested quadratic has no numeric factors or lacks estimable columns. |

## Canonical analysis

A fitted full quadratic with at least two numerically coded factors reports the
eigenvalues of the symmetric second-order matrix on the analysis scale, in ascending
order. A diagonal entry is a square coefficient. An off-diagonal entry is half the
corresponding numeric interaction coefficient. The classification is `ridge` when
the [curvature matrix is rank deficient](study-effects.md#predictions-and-supported-region).
Otherwise all negative eigenvalues give `maximum`, all positive eigenvalues give
`minimum`, and mixed signs give `saddle`.

Each categorical cell fixes its own combination of levels, which can change the linear
coefficients through interactions. The stationary point of the fitted surface solves
`2 B x = −b`, where `B` is the second-order matrix and `b` the cell's linear
coefficients. Blocks are additive and do not change this point. A ridge reports no
unique point. A stationary coordinate gives its coded value and its natural value
`center + half-range × x` as a decimal string. Each factor reports whether its
coordinate is within the inclusive planned range, using a tolerance of 10⁻⁹ coded
units. This check is per factor.

The [surface calibration](../evidence/2026-12-06-effects-surface-calibration.md)
measures lack-of-fit and curvature calls on known surfaces. The pointwise mean
interval at the fitted stationary point can understate uncertainty about the
true maximum because the fitted location is itself uncertain.

## Equivalence within a declared margin

Each [equivalence target](analysis-plan.md#labels-and-declarations) uses the marginal
contrast of its level minus its reference level from the response's fitted model.
It averages other factors and blocks over their planned levels as the Effects
margins do. The `tost_interval` rule version 1 reports the estimate, the pointwise
1 − 2α interval using the fit's residual degrees of freedom, and the larger of the two
one-sided p-values. The pinned 0.05 test level gives a 90% interval. Log-scale fits compute
the tests against logged ratio bounds and report the estimate and interval as ratios.

The verdict is `equivalent` when both endpoints are strictly inside the declared bounds
and `not_shown_equivalent` otherwise. Equivalence requires a fit with residual degrees of freedom.
If the fit no longer supports a target's contrast, its result is null. The read flags a
target declared after its response had results. The two-sided Effects test still reports
**Not detected** if the effect fails its detection test.
