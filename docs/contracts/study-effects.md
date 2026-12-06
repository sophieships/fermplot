# Experiment effects

**Status:** Pure module, experiment read and the experiment's Effects tab, 2026-11-16, on the terms
accepted in [#2107](https://github.com/sophieships/fermplot/issues/2107). The read fits on
request and stores nothing; no job or stored result calls the model.

`backend/app/services/study_effects.py` fits one model to one response of one experiment and
returns either the fit or a named refusal with no number. It is the one inferential method
the [scientific workbench](scientific-workbench.md) accepts.

## Inputs

- **Units.** A unit is what the fit counts one time: one `independent` design unit, or
  one replicate group of `grouped` design units. The fit treats the units as independent
  of each other. A unit has an id, a block label or none, one level per declared factor
  (text) and its values. A unit from a replicate group has one value for each run of
  the group; a missing value is `None`. Each unit says whether each of its design units
  has a declared replicate kind. The [experiment read](#the-experiment-read) groups runs into
  units.
- **Factors.** The declared factor names, in the order results report them.
- **Scale.** `raw` or `log` (natural logarithm), declared on the response when it is
  created (see [the experiment read](#the-experiment-read)) and reported with every result. It is
  never chosen from a fit.
- **Confidence level and power.** The read takes both from the experiment's pinned
  [convention version](analysis-conventions.md). The test level is one minus the
  confidence level. Version 1 gives 95% intervals, a 5% test level, and 80% power.

The designed blocks and levels are those of every unit given, including units left out.
A factor's levels are ordered by value when every level reads as a finite decimal, and as
text otherwise; units with no block label form one block, ordered first. The first level
in that order is the reference for effects.

## The unit

A unit's response is the mean of its present values on the analysis scale: on the log
scale the mean of the logarithms, which is the geometric mean of the values.
A unit with no present value is left out of the fit and counted as `missing_response`; it
still declares the design. A unit whose replicate structure is undeclared refuses the
whole fit.

The Effects tab counts each fitted unit once and counts only the runs whose values
contributed to those units. A run with no value can still appear among its group's run IDs.

## The model

Ordinary least squares on the unit responses with an intercept and these terms, in this
order:

1. the block, when the experiment has more than one;
2. each factor, as a categorical term at its designed levels;
3. each two-factor interaction of the declared factors, in factor order.

The terms are fixed by the design: the caller cannot add, drop or reorder them. One factor
has no interaction. Interactions of three or more factors are not in the model and fall
into the residual. Columns are treatment-coded against each reference level; no reported
number depends on the coding.

Units are put in order of their ids before anything is computed, and the fit is a
Householder QR decomposition in binary64, so the same units in any order give the same
result to the bit on one platform. `STUDY_MODEL_VERSION` is 3 and is bumped whenever a
change alters a reported number or changes the fit's output.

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
in it: the model's estimate averaged with equal weight over the blocks, and its
interval, estimate ± `t(1 − α/2, n − p)` × standard error, where `α` is the test level.
With three or more factors,
the fit can estimate a full combination from its main effects and two-factor terms
even when that combination has zero units used.

**Margins.** For each level of the block and of each factor, its estimated marginal mean:
the model's estimate averaged over a grid of every block and every level of every other
factor, each grid point weighted equally, however many units sit at it. A cell with many
units counts no more than a cell with one. In a balanced design the margin is the raw
marginal mean; in an unbalanced design it is not.

**Effects.** For the block and each factor, each level's margin against the reference
level's: a difference, with its interval, the smallest effect the design resolves and
the call. Interactions report no effect: a term with several degrees of freedom has no
single effect or interval, so its nested test is what is shown, for a 2 × 2 interaction
too.

The block is additive, so its effect is one number for the whole design. With two blocks
and two factors, where every cell has its own mean, it is the average of the cells'
differences between the blocks, each cell weighted by `n₁n₂ / (n₁ + n₂)` for the units it
holds in the two blocks. Where the blocks differ by more in one cell than in another, the
effect is that weighted average and not the difference in any one cell.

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

## Resolved, and the smallest resolvable effect

An effect is **resolved** when its interval excludes no difference, that is when
`|estimate| > t(1 − α/2, n − p)` × standard error. Otherwise it is **not resolved by this
design**. A term is resolved when its `p` is below the test level. Each effect and term is judged
alone; there is no correction across them
([#2155](https://github.com/sophieships/fermplot/issues/2155)).

The smallest resolvable effect is `λ` × the effect's standard error, where `λ²` is the
noncentrality at which a noncentral `F(1, n − p)` exceeds its critical value at level
`α` with the pinned power. This is also the power of the two-sided `t` test at level `α`. The standard
error uses the fitted `s`, so the figure is itself an estimate. Its purpose is that "not
found" and "could not have been found" read differently.

## The log scale

Cell means and margins are back-transformed: the exponential of a mean of logarithms, a
geometric mean, not an arithmetic one. Effects are ratios, the exponential of the
difference, and their intervals are the exponentials of its bounds. The smallest
resolvable effect is the ratio `exp(λ × standard error)`; a ratio below its reciprocal is
resolved as readily. The residual figures are in natural-log units.

## A residual of zero

Arithmetic leaves rounding error where the model reproduces the data, and a ratio of two
such errors is not a test statistic. So a sum of squares whose root mean square is at
most 10⁻¹² of the responses' root mean square is zero, and an estimate that small is zero:
the residual, a term's sum of squares, an effect.

When the residual sum of squares is zero every interval has zero width and every smallest
resolvable effect is zero, a ratio of one on the log scale. A term with a non-zero sum of
squares then has `F` infinite and `p` zero, a term with a zero sum of squares has `F` zero
and `p` one, and no unit has a standardised residual. The experiment read reports every term's
`F` as null then.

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

## The experiment read

`GET /api/experiments/{experiment_id}/effects` fits the model to every active response of
the experiment, or to the `response_ids` given, each on its declared scale. It is a workspace
viewer read of one snapshot, answered `no-store`; an experiment or response outside the active
workspace is a `404`. A cohort that cannot be read whole is a `409` and a result over the prepared
payload bound a `413`, as for the summary. The result carries the experiment's
`record_revision` and `context_revision`, the model version, the number of active
responses and one entry per fitted response: `fitted` with the fit, `refused` with the
refusal, or `withheld` with its reason.

Before predicting cell means for a fit, the read checks the product of the factor level
counts against a shared cell budget. The budget is the 5 MiB prepared-payload limit
divided by the minimum JSON size of a cell for that number of factors, rounded down.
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
shortest decimal form, so `0.50` and `0.5` are one level. Recorded values are not read.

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
points stays in when each of its levels occurs in a unit that includes a non-center
design point. Otherwise the read counts its runs as `centre_point_off_grid`. The read
supplies every other eligible unit with complete planned levels to the model. Each
response reports the counts of left-out runs under `exclusions`.

The model derives its levels from every unit the read supplies, including units without a
response. It requires at least one used unit in each block, at each factor level and at
each combination of levels for every pair of factors.

**Values.** A unit's values are its runs' retained values of the response. When any of
them is stale, not yet computed or unreadable the response is withheld as
`responses_not_current`, and when none has a value it is withheld as `no_current_values`.
A current outcome without a value is a missing value, so a unit with no value is
`missing_response`.

**Order.** Without an analysis plan revision, every response is refused as
`analysis_plan_missing`. With a plan, the read checks `replicate_group_inconsistent`
first. It then checks for active
factors (`no_factors`) and declared replicate kinds (`undeclared_replicates`). For each
response it then checks `responses_not_current` and `no_current_values` before applying
the model's refusals.

**Choices.** Each response names the current analysis plan revision and its pinned
convention version, including when the fit is refused or withheld. The choices cover the
applicable rules and settings marked `effects_read` in the [register](analysis-choices.md).
Test level and power cite the pinned convention. Default methods cite their rules and the
facts the read can name. The design levels follow the reference-level rule's order.
Raw scale cites the default rule. Log scale cites the change that created the response
and carries `non_default: true`. The fit also reports the test level and power it used.
A response without a plan has null versions and omits the convention choice. It retains
its exclusions and the available design facts.

**Inputs digest.** Each response carries the canonical digest (`ARTIFACT_V1`) of the
model version, analysis plan revision, convention version, scale, each active factor's
ID and latest version, and, for each unit
in id order, its id, block, whether its replicate structure is declared, levels by factor
id and, for each run, its cell's retained result id, freshness and sorted freshness
reasons as the results matrix reports them. A recomputed result, a changed level, factor
version or replicate declaration, a cell that goes stale, or a new model, plan or
convention version changes it. Run order and unit labels are outside the digest. The digest
is null when the plan is missing or a replicate group forms no unit. Including the plan
and convention versions changes digests from earlier reads. Artifacts, boards and
completion manifests store no Effects digest. The frontend caches the live read by
experiment revision.

**Names.** Each response carries its `output_unit` as the summary reports it: the output
unit of its first eligible value, null when the output has no unit or no value is eligible.
Wherever the read names a unit by `unit_id`, in the fit's units, left-out units, outlier
test and the refusal, it also carries `unit_name`: the name of the run of the design
unit with that id, as the results matrix names the run.

**The tab.** The experiment's results show the read in an Effects tab: for each response its
scale, the runs not in the model, the terms with `F`, degrees of freedom, `p` and the
call, the effects with interval, smallest resolvable effect and the call, the residual
standard deviation, the units left out and the outlier test result or why it is
unavailable. If there is no fit, the tab shows the refusal or why the fit is withheld.
Log-scale effects are shown as ratios. The tab displays the test's significance level
as a percentage. The Choices disclosure shows the plan revision when available, along
with choice labels, values, and origins.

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
intervals cover a known truth and how often a term with no true effect is called resolved,
on regenerated campaigns of the pilot's design with and without its planted effects;
`python -m scripts.study_calibration` from `backend/` repeats it.

## Not covered

Mixed models or random blocks, optimisation across responses, model selection, outlier
removal, free-form regression, power-driven design, adjustment across responses,
effects or terms, covariates, numeric factors as straight lines and interactions of
three factors. Each response is fitted alone, and the read reports how many responses
are active beside those it fitted.
