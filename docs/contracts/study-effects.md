# Study effects

**Status:** Pure module, 2026-11-16, on the terms accepted in
[#2107](https://github.com/sophieships/fermplot/issues/2107). Nothing in the product
computes or stores the model yet: no route, job, stored result or screen calls it.

`backend/app/services/study_effects.py` fits one model to one response of one study and
returns either the fit or a named refusal with no number. It is the one inferential method
the [scientific workbench](scientific-workbench.md) accepts.

## Inputs

- **Units.** Each unit is a biological replicate: an id, a block label or none, one level
  per declared factor (text) and its values. A unit with several values holds its
  technical replicates; a missing value is `None`. Each unit says whether the study
  declared its replicate structure. The caller groups runs into units.
- **Factors.** The declared factor names, in the order results report them.
- **Scale.** `raw` or `log` (natural logarithm), declared on the response before its first
  fit and reported with every result. It is never chosen from a fit.

The designed blocks and levels are those of every unit given, including units left out.
A factor's levels are ordered by value when every level reads as a finite decimal, and as
text otherwise; units with no block label form one block, ordered first. The first level
in that order is the reference for effects.

## The unit

A unit's response is the mean of its present values on the analysis scale: on the log
scale the mean of the logarithms, so technical replicates combine as a geometric mean.
A unit with no present value is left out of the fit and counted as `missing_response`; it
still declares the design. A unit whose replicate structure is undeclared refuses the
whole fit.

## The model

Ordinary least squares on the unit responses with an intercept and these terms, in this
order:

1. the block, when the study has more than one;
2. each factor, as a categorical term at its designed levels;
3. each two-factor interaction of the declared factors, in factor order.

The terms are fixed by the design: the caller cannot add, drop or reorder them. One factor
has no interaction. Interactions of three or more factors are not in the model and fall
into the residual. Columns are treatment-coded against each reference level; no reported
number depends on the coding.

Units are put in order of their ids before anything is computed, and the fit is a
Householder QR decomposition in binary64, so the same units in any order give the same
result to the bit on one platform. `STUDY_MODEL_VERSION` is 1 and is bumped whenever a
change alters a reported number.

## What it reports

**Residual.** Standard deviation `s`, degrees of freedom `n − p` (units used minus
columns) and sum of squares, on the analysis scale.

**Terms.** For each term, its sum of squares, degrees of freedom, `F` and `p`. Each row
compares the model holding every term that does not contain this one, with and without
this term (type II sums of squares, respecting marginality):

| Term | With | Without |
| --- | --- | --- |
| Block | the full model | the full model without the block |
| Factor A | every term not containing A, plus A | every term not containing A |
| A × B | the full model | the full model without A × B |

`F` is the term's mean square over the full model's residual mean square, and `p` is from
`F(term df, residual df)`. In a balanced design these rows are the textbook analysis of
variance table. In an unbalanced design they do not add up to the total sum of squares.
The row of an interaction is its nested test, reported with `F`, both degrees of freedom
and `p` beside the intervals.

**Cell means.** Every combination of the factors' levels, with the number of units used
in it: the model's estimate averaged with equal weight over the blocks, and its 95%
interval, estimate ± `t(0.975, n − p)` × standard error. With three factors a combination
with no unit is still estimated, from the two-factor terms, and shows zero units.

**Margins.** For each level of the block and of each factor, its estimated marginal mean:
the model's estimate averaged over a grid of every block and every level of every other
factor, each grid point weighted equally, however many units sit at it. A cell with many
units counts no more than a cell with one. In a balanced design the margin is the raw
marginal mean; in an unbalanced design it is not.

**Effects.** For the block and each factor, each level's margin against the reference
level's: a difference, with its 95% interval, the smallest effect the design resolves and
the call. Interactions report no effect: a term with several degrees of freedom has no
single effect or interval, so its nested test is what is shown, for a 2 × 2 interaction
too.

**Units.** The units used, each with its response on the analysis scale, the number of
values averaged and its standardised residual; the units left out and why; and the unit
with the largest absolute standardised residual. The standardised residual is
`e / (s √(1 − h))`, with `h` the unit's leverage. It is absent for a unit whose leverage
is one (within 10⁻⁹), because such a unit alone fixes a term's estimate and its residual
is zero by construction. The largest residual is a flag; no unit is ever removed.

## Resolved, and the smallest resolvable effect

An effect is **resolved** when its 95% interval excludes no difference, that is when
`|estimate| > t(0.975, n − p)` × standard error; otherwise it is **not resolved by this
design**. A term is resolved when its `p` is below 0.05. Each effect and term is judged
alone; there is no correction across them
([#2155](https://github.com/sophieships/fermplot/issues/2155)).

The smallest resolvable effect is `λ` × the effect's standard error, where `λ²` is the
noncentrality at which a noncentral `F(1, n − p)` exceeds its 5% critical value with
probability 0.80. This is the power of the two-sided `t` test at the 5% level. The standard
error uses the fitted `s`, so the figure is itself an estimate. Its purpose is that "not
found" and "could not have been found" read differently.

## The log scale

Cell means and margins are back-transformed: the exponential of a mean of logarithms, a
geometric mean, not an arithmetic one. Effects are ratios, the exponential of the
difference, and their intervals are the exponentials of its bounds. The smallest
resolvable effect is the ratio `exp(λ × standard error)`; a ratio below its reciprocal is
resolved as readily. The residual figures are in natural-log units.

## A residual of exactly zero

When the residual sum of squares is exactly zero every interval has zero width and every
smallest resolvable effect is zero, a ratio of one on the log scale. A term with a non-zero
sum of squares then has `F` infinite and `p` zero, a term with a zero sum of squares has
`F` zero and `p` one, and no unit has a standardised residual.

## Refusals

Checked in this order, each a closed code with the unit or the term and levels that
decided it:

| Code | When |
| --- | --- |
| `undeclared_replicates` | a unit's replicate structure is undeclared |
| `non_finite_response` | a unit has a NaN or infinite value |
| `non_positive_response` | on the log scale, a unit has a value at or below zero |
| `single_level_factor` | a factor has fewer than two designed levels |
| `empty_cell` | a block, a factor level or a combination of two factors' levels has no unit used; for the block the factors are empty and the level is the block label |
| `no_residual_degrees_of_freedom` | units used do not exceed the model's columns |
| `rank_deficient` | the first term, in model order, whose columns depend on earlier ones, such as a block confounded with an interaction |

No column is ever dropped to make a fit possible. A call with no factor, a factor named
twice, a repeated unit id, a unit without exactly one level per factor, a value that is
not a number or a level that is not text raises `ValueError`.

## Evidence

`backend/tests/test_study_effects.py` holds the analytic cases: noiseless balanced,
unbalanced and three-factor designs that recover every planted effect, and noisy designs
whose numbers the test derives from balanced, one-way and two-level formulas.
`backend/tests/test_study_effects_oracle.py` is the external oracle: it reproduces the
printed analysis-of-variance tables of two published experiments (Montgomery's battery
life, two factors without blocks; Box, Hunter and Hunter's penicillin yield, one factor in
blocks) and checks an unbalanced blocked two-factor design against an independent fit in
another coding. A published design with two factors and blocks, calibration on regenerated
planted-effect campaigns and the alpha study's measurements in #2107 are required before
the model ships.

## Not covered

Mixed models or random blocks, optimisation across responses, model selection, outlier
removal, free-form regression, power-driven design, multiplicity, covariates, numeric
factors as straight lines and interactions of three factors. Each response is fitted
alone; how many responses of a study were modelled is for the caller to report.
