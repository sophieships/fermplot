# Effects models

Ordinary least squares on the unit responses with an intercept and these terms, in this
order for the terms selected:

1. the block, when the experiment has more than one;
2. each factor, with one centered linear column or treatment columns for its levels;
3. each two-factor interaction of the declared factors, in factor order;
4. the square of each numerically coded factor, in factor order.

The [analysis plan](analysis-plan.md) can select `main_effects` (block and factor terms),
`two_factor_interactions` (also interactions), or `full_quadratic` (also squares). When it
leaves `effects_model` unset, Effects uses the suggestion from the admitted design units
and the declared objective of the active primary response. The rule
`effects_terms_suggested_from_design` version 4 suggests `full_quadratic` if the response
maximizes or minimizes, the design has at least one numeric coding, and the quadratic
model has full column rank and at least one residual degree of freedom. Otherwise it uses
the two-factor model to decide whether the design is a screening design. A design is a screening design
(`screening: true`) when the model with all two-factor interactions lacks full column
rank or at least one residual degree of freedom. It gets `main_effects` with reason
`screening_design`. Other designs get `two_factor_interactions` with reason
`supports_two_factor_interactions`. A quadratic suggestion has reason
`supports_full_quadratic`.

Effects selects the model once for all responses, before reading their values. A request
for `two_factor_interactions` on a screening design with interactions is refused for each
response. The refusal names the first interaction whose model prefix lacks rank or residual
degrees of freedom on the design's units. A response whose fitted units cannot support the
selected model is refused. Each fit reports `screening` based on the units that supplied
its response. It uses the same rank and residual degrees of freedom checks as the model
suggestion. A single factor has no interaction. For a quadratic, residual
degrees of freedom are checked before rank. A rank refusal names the first dependent term
in model order, with a square represented by the factor twice. In a two-level factorial
with center runs and spare residual degrees of freedom, the second square is dependent.

**Factor coding.** An [analysis plan](analysis-plan.md) can set a factor's coding to
`number` or `categories` for every response. A model that the chosen coding makes
unfittable returns its fit refusal. For unset factors, the default rule
`numeric_coding_from_design` version 1 codes a
declared numeric factor as numbers when it has exactly two distinct non-center levels.
For other declared numeric factors, Effects first checks the plan's model, or the
categorical model suggestion when the plan leaves the choice unset, using categorical
coding and the units that coding admits. If that model lacks rank, residual degrees of
freedom, or a required combination of levels, Effects also codes a numeric factor as
numbers when its non-center levels do not cross every level of another factor.
Every other factor is categorical and uses treatment columns against its reference level.
Numeric columns use `(x − center) / half-range`. The center is the midpoint of the smallest
and largest admitted planned levels, and the half-range is half their difference.
Effects parses the planned level text and computes the coding in decimal before
converting it to binary64. Each interaction is a product of its parent terms' columns. Margins and cell means
average each square over the numeric levels as the mean of their squared codes.

Units are put in order of their ids before anything is computed, and the fit is a
Householder QR decomposition in binary64, so the same units in any order give the same
result to the bit on one platform. `STUDY_MODEL_VERSION` is 11. Changes to authored
codings enter the Effects inputs digest through the analysis plan revision.

## Canonical analysis

A fitted full quadratic with at least two numerically coded factors reports the
eigenvalues of the symmetric second-order matrix on the analysis scale, in ascending
order. A diagonal entry is a square coefficient. An off-diagonal entry is half the
corresponding numeric interaction coefficient. The classification is `ridge` if any
absolute eigenvalue is at most 10⁻⁹. Otherwise all negative eigenvalues give
`maximum`, all positive eigenvalues give `minimum`, and mixed signs give `saddle`.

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
and `not_shown_equivalent` otherwise. A refused or withheld fit has no equivalence result.
If the fit no longer supports a target's contrast, its result is null. The read flags a
target declared after its response had results. The two-sided Effects test still reports
**Not detected** if the effect fails its detection test.
