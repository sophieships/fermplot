# Experiment effects

Inferential linear modeling for designed experiments, evaluating one active response at a time on its declared `raw` or `log` (natural logarithm) analysis scale. If the design or data cannot support valid inference, Effects returns a closed refusal or withholding reason and no numeric estimate.

## Experimental units and inputs

- **Units:** each admitted unit counts once. An `independent` planned unit contributes one unit; a `grouped` replicate group averages its runs' present responses on the analysis scale into one unit (geometric mean on `log`). Group members must share a block, whole-plot label, and planned factor levels (`replicate_group_inconsistent` otherwise). Any admitted unit with `unspecified` replicate kind or missing group name refuses the entire fit (`undeclared_replicates`).
- **Exclusions:** reference runs never enter the cohort. Home runs outside the model are counted under `archived`, `unplanned`, `blank`, `unclassified`, `validation`, `levels_missing`, `centre_point_off_grid`, or `unexecuted`.
- **Factors and blocks:** factors follow design position order. Levels sort numerically when all parse as finite decimals and lexically otherwise; units without a block label form the first block. The first level in order is the categorical reference level. Mixed units within a numeric factor return `factor_units_differ`.
- **Scale and conventions:** `analysis_scale` (`raw` or `log`) is fixed when the response is created and cannot change afterward. Confidence level, test level `α = 1 − confidence`, and target power come from the experiment's pinned [analysis plan](analysis-plan.md) convention version (version 1: 95% confidence, `α = 0.05`, 80% power).
- **Censoring gate:** following the order-statistic rule in D. R. Helsel (2005), *Nondetects and Data Analysis: Statistics for Censored Environmental Data*, a fit is withheld (`censored_response`) whenever a selected censored observation can change a unit's response. `max:v1` remains exact when there are no right-censored values and all left-censored limits are at or below the maximum. `min:v1` remains exact when there are no left-censored values and all right-censored limits are at or above the minimum. Stale or uncomputed admitted cells withhold the entire response (`responses_not_current`).
  - Every other method treats any selected censored observation as able to change the response.

## Linear model, coding, and model selection

Ordinary least squares (Householder QR in binary64, with units sorted by ID for bitwise determinism) fits an intercept plus selected terms in order:

1. additive block indicators, when more than one block exists;
2. main effects (centered linear column for numeric coding, treatment indicators for categorical coding);
3. two-factor interactions in factor order;
4. quadratic squares of numerically coded factors in factor order.

For both design families multiply each stored binary64 coordinate by itself and round once, including before averaging over levels. Training, prediction, equipment enclosures and reference rows use the same operation (IEEE 754-2019, §5.4.1).

For independent and split-plot models, Effects checks the design matrix through each term in order, including the intercept. For the rank check alone, it divides each nonzero column by its Euclidean norm. The first term that introduces a zero column or brings the smallest singular value of the normalized matrix to or below `10⁻¹²` times its largest is rank deficient (`rank_deficient`).

Column scaling follows Belsley, Kuh and Welsch (1980), [as illustrated by Wicklin](https://blogs.sas.com/content/iml/2020/01/29/collinearity-diagnostics-centering.html). The threshold is the Effects numerical policy. Numerical rank follows Golub and Van Loan, [*Matrix Computations*, 4th ed., section 5.4.1](https://www.press.jhu.edu/books/title/10678/matrix-computations).

A factor with one planned level retains its own refusal (`single_level_factor`) when interactions are requested. If the main terms have residual degrees of freedom, report the first deficient main term (`rank_deficient`) before attributing failure to an interaction (`interaction_not_estimable`).

### Response origin and numerical precision

Independent-unit model version 45 and split-plot version 42 fit differences from a common reference. On the raw scale use the point in the range of reported unit means closest to zero. This preserves small means and keeps a common large mean out of the projection even when one unit includes a zero reading. Average each group of represented binary64 readings exactly and retain the high and low binary64 parts of its difference from the origin. This also keeps two adjacent readings distinct when their differences round to the same value. Direct QR fits without a leading column of ones keep the supplied origin, including fits on rows already multiplied by unequal weights.

If the represented unit means are all equal, an intercept fits their common difference from the origin exactly. Use that solution with zero slopes and residuals in every model containing the intercept. Compare the unit means before rounding them for reporting.

On the log scale take natural logarithms of the represented readings and average within each unit at 50 decimal digits of precision. Round unit means to 40 fractional places to discard guard digits. Subtract the point in the range of these means closest to zero and keep each difference in two parts as on the raw scale. For example, readings 2 and 8 in one unit give the same fitted input as a single 4, even when both appear together in an otherwise constant fit.

For an intercept model, translations that preserve the represented differences and decimal zero checks preserve residuals, term tests, contrasts, standard errors and detection calls up to rounding. Multiplying positive observations by a common factor has the same interpretation when the log differences remain representable. Restore the origin for absolute levels and interval endpoints only. The reported endpoints round to binary64, so a gap smaller than one representable step can disappear. Differences already lost in the supplied readings cannot be recovered.

Let ε be binary64 machine epsilon, κ the 2-norm condition number of the column-normalized design evaluated on its triangular factor. For `X = QR` with εκ above 10⁻¹², form `W = X R⁻¹` with extended-precision dot products and factor W again. This right preconditioning preserves the span of every column prefix because the transformation is upper triangular. The new columns are nearly orthonormal, so a weak direction in X need not set the accuracy of every projection. Map the solved coefficients back through the same transformation. See Golub and Van Loan, [*Matrix Computations*, 4th ed., chapter 5](https://www.press.jhu.edu/books/title/10678/matrix-computations).

For centered responses z, use iterative residual refinement following [Björck (1967)](https://doi.org/10.1007/BF01939321). Form the defect `d = z − Xb` with extended-precision dot products, retaining earlier coefficient corrections as separate summands. Solve for the correction using the QR factors. With Q the fitted orthonormal basis, the residual is `d − QQᵀd`. Repeat while the norm of `Qᵀd` exceeds both the residual norm and the response floor, up to five corrections. Retain the coefficients as a leading value and a correction for contrast evaluation.

The iteration cap uses the rank cutoff as a scale estimate. At κ = 10¹² the fifth power of εκ is below ε. The response floor is `m = min(ε ‖z − mean(z)‖, g / 4)`, where g is the smallest positive spacing between distinct centered responses (infinity for a constant response). Report zero residual variance when the final residual norm is at most `τ = max(10⁻¹² ‖d‖, m)`. This numerical convention does not establish that future measurements have no noise.

Five corrections can fall short when readings differ by many orders of magnitude, and the result then depends on the order of the rows. A residual below 2⁻⁵² times the response norm also loses digits, because the response keeps about 106 bits. In both cases solve the normal equations by rational arithmetic within the budget below, and round the coefficients and residuals once before applying τ. For the second case require positive replicate variation, a residual above the response floor, or a floor below ε times the centered norm. Otherwise keep the refined solution. Using the full norm for this last comparison would force an exact solve for nearly every term of an error-free response with nonzero mean.

For larger systems outside that budget, keep the QR factors. Form each defect exactly from the stored rows, represented response and accumulated corrections, rounding once per element. Continue for at most 16 more corrections. Withhold the fit if the projected defect still exceeds both the residual norm and the applicable response floor. This keeps the solve linear in the number of settings for a fixed number of columns.

Compare norms before squaring. If a residual mean square can be subnormal, compute the residual sum from the original observations using the [term calculation](#response-origin-and-numerical-precision) below. Keep it unrounded for comparison with pure error. Scale by a power of two before taking the root and restore the scale afterward. Repeat this check for a deleted fit. For projected lengths use the unsquared norm.

Withhold the fit with `non_finite_response` if a required sum of squares or mean square overflows binary64 or underflows to zero, or if a fitted comparison, studentized residual, block ratio or interval overflows its reporting scale. Also withhold the fit when a log estimate or bound exponentiates to zero, or when a term with positive error variance has an overflowing F statistic. These fit-level refusals name no unit.

For an outlier whose removal accounts for at least half the fitted residual SS, compute its studentized residual as `r s / s_deleted` from the two unsquared scales. For the other units use `r √((ν − 1) / (ν − r²))` directly.

A deleted refit keeps the planned factor coding and recomputes the response origin and unit differences from the remaining readings. The same raw or log scale and numerical zero rules apply.

For independent units, the model with a mean per setting and an offset per block contains every fitted column. If its exact replicate differences establish positive pure error, the fitted model must also have positive residual variance. In this case ignore the response floor when stopping refinement and retain the computed residual, including in reduced and deleted fits. Recompute the replicate differences on retained units for each deletion. Use the same decimal and logarithm checks as for pure error.

If a fitted two-level column accounts for almost the entire response spread, compute the floor from differences within its levels. Apply this when both g and the nonzero norm of the within-level differences are below √ε times the centered response norm. Subtract the first centered value in each level before taking the norm. This keeps a large block shift from erasing small changes within blocks.

For the decimal zero check, average the original shortest round-trip decimal readings in each unit. On the log scale average their logarithms at 60 decimal digits. Let e be the differences from the represented analysis means. Report zero if the refined residual plus `e − QQᵀe` meets the same threshold τ. Include readings of both signs and a zero origin.

For raw singletons require ‖e‖ ≤ g/4. For groups and logs use the smallest positive spacing of the recorded means in this check, rounding logged means to 40 places for spacing. Require each log correction to be at most one binary64 step at 1.

On the raw scale a group's correction can exceed one step at the mean when its readings nearly cancel. Accept such a correction only if every member's binary64 step is at most 1 and at most the place value of the last nonzero digit in its shortest decimal. The unit bound protects integer differences above 2⁵³. The represented readings remain the inputs to coefficient and variance estimates.

Term tests and contrasts use the binary64 model rows. In a weak direction, rounding a planned coordinate can change the sign or detection of an effect, even when the residual variance is zero. A small perturbation of a planned level can leave every stored code unchanged.

See [Contact and ties](#contact-and-ties) for how to report exact fits.

Evaluate each contrast as `cᵀb + cᵀδ` before rounding. For marginal means and their contrasts, split each exact weight in c into its binary64 value and the remainder, and include both. Without the remainder, a weight of one third turns canceling coefficients of 2⁵⁴ into an error of about one unit.

Evaluate a marginal mean or contrast [exactly](#contact-and-ties) before any check for zero if its size is within the precision guard defined there. The size of the interval does not matter, because cancellation can also move an estimate far from its decision boundary. An exact value has no tolerance for zero. The following check applies to predictions and to systems too large to solve.

With zero residual variance count a difference within `τ Σⱼ |cⱼ| ‖rowⱼ(R⁻¹)‖` of zero as numerical zero. Otherwise any nonzero difference would trigger detection. For exact-fit differences also check the estimate plus `cᵀR⁻¹Qᵀe` against the same threshold when the decimal check applies.

For a balanced split plot, first project the unrounded unit means onto plot means and deviations from those means. For log fits retain the guard digits through this projection and round its results to 40 fractional places. Rounding each logarithm first can produce spurious variation between identical ratios.

The balanced model space splits into these same orthogonal subspaces. Fit the projected responses separately for stratum error, term tests and marginal contrasts. Each stratum uses its own τ and the corresponding projection of e. This keeps error in one stratum from setting the precision of the other.

A marginal mean can depend on both strata. Average its row c over every subplot factor to get c̄. The part c̄ varies only between whole plots and c − c̄ varies only within them, so each part takes its variance from its own stratum. If c = c̄ on the unrounded codes, the mean has no within-plot error, and its estimate and degrees of freedom also come from the whole-plot stratum alone. Evaluate such a mean on c̄, because the rounded codes in c would add a small part of a large within-plot slope.

Solve each stratum on its projected unit means. Use the whole-plot solution for the part between plots and the subplot solution for the part within plots. Rounding interaction products can otherwise carry a large within-plot slope into a whole-plot contrast.

If one stratum has no error, take its part of a mean from the [tested settings](#contact-and-ties). The part between plots is the average of the plot means at the fixed whole-plot levels. The part within plots is the average reading at the fixed levels minus that average of plot means. If neither stratum has error, the two parts add up to the average reading at the fixed levels.

With positive residual variance count a contrast within 10⁻¹² √ν times its own standard error of zero as numerical zero, where ν is the residual degrees of freedom. Computing the tolerance on each coefficient separately can hide a real difference when the coefficients are poorly determined. For predictions and other noncontrast rows use `10⁻¹² ‖d‖ Σⱼ |cⱼ| ‖rowⱼ(R⁻¹)‖` as the centered zero threshold. With positive variance cap this threshold at 10⁻¹² √ν times the residual standard deviation. Near a ridge the rounding bound of the coefficients alone can exceed the whole fitted slope.

For each Type II test, factor the augmented model with the reduced columns first. Refine the reduced residual using that prefix and project it onto the remaining orthonormal columns. Initially set the term sum of squares to zero if the projection norm is at most 10⁻¹² times the reduced residual norm. With a zero error denominator, also apply the response floor m to the projection itself and repeat the check after adding the reduced residual of the decimal corrections. This prevents an infinite F statistic from a term below the response floor.

If the response floor determines the threshold and the projection length lies within 2⁻²⁰ of it in relative terms, compare the squared lengths before rounding. On the stored rows with the represented readings, and again with the recorded readings when applicable, use the difference between the two exact explained sums of squares. Require both to exceed the squared floor. This keeps a last-bit change in the factorization from reversing the test.

The limit of 10⁻¹² times the reduced residual norm can also hide a real effect beside a large omitted interaction. With a zero error denominator, compute a term that only this limit removes by the exact method below. Restore it if its represented and recorded sums of squares are both positive and its norm exceeds m. Keep zero if neither kind of reading fits the full model exactly, because the same rounding can explain the term. On the log scale also require a norm above 10⁻³⁸ times the square root of the unit count.

For independent fits and split-plot strata, recheck term p-values and pointwise widths within 2⁻²⁰ relative to the decision boundary. Repeat the full term and pointwise calculations when εκ exceeds 2⁻²⁶ or the residual mean square is subnormal. With positive variance, let the radius be 10⁻¹² times the reduced residual norm. If it exceeds 2⁻²⁰ times the residual SD, recheck terms whose original projection lengths are within this radius of zero or the critical length. This covers cancellation beside a large omitted interaction. The windows select extra computation only.

**Exact sums of squares.** Combine the units at each distinct model row. With nᵢ units and total Tᵢ at row xᵢ, the normal equations need only `Σ nᵢ xᵢxᵢᵀ` and `Σ Tᵢ xᵢ`, so replication adds no work. If a set of independent columns has as many distinct rows as columns, it fits the mean of each row exactly. Its explained sum of squares is then `Σ Tᵢ² / nᵢ`, without elimination and at any size. This covers the residual of every complete two-factor crossing with its interaction.

Solve any other column set by fraction-free elimination. Clear the design denominators and limit distinct rows times columns to 32,768. Within that, admit up to 32 columns if their count times the longest integer in bits is at most 4,096. Admit more columns if their Gram matrix is within the 150,000 bits allowed for [exact means](#contact-and-ties). A term needs only its own reduced and augmented columns, not the full model. Above this limit use the following checks.

**Larger systems.** Solve the integer normal equations by p-adic lifting ([Dixon 1982](https://doi.org/10.1007/BF01459082)), with at most 4,096 digits in a base near 2²⁰. Check each reconstructed fraction vector ([Monagan 2004](https://doi.org/10.1145/1005285.1005321)) against the original equations before using it.

If that solve exceeds the work limit, use the [QR factors](#response-origin-and-numerical-precision) to propose corrections to b. Form Xᵀ(y − Xb) exactly after each correction. Require the squared norm of the proposed fitted correction to be at most 2⁻¹¹⁰⁴ on the response scale. In integer units, also limit it to 2⁻²⁵⁶ times the smaller of the squared residual norm and one. Withhold the fit if the correction stops shrinking by half before this.

Use twice the norm of the proposed correction as a numerical bound on the remaining fitted error for a design that passed the rank check. The explained variation exceeds bᵀXᵀy + bᵀXᵀ(y − Xb) by the square of the remaining fitted error. Carry both limits through subtraction and through the calculation of contrast weights. Use the smaller supported statistic for detection. If the limits leave open whether a term has zero or positive mean square, or a positive mean square rounds to zero, refuse the fit with `non_finite_response`.

**Decisions.** Recompute sums of squares on the stored columns and unrounded represented unit means. For a stratum use its projected unit means and its degrees of freedom. For pointwise contrasts use the same F test with one numerator degree of freedom.

Evaluate the F tail by a finite incomplete beta series at 50 digits when either degree of freedom is even. Use symmetry to put the integer shape second (Abramowitz and Stegun, *Handbook of Mathematical Functions*, sections 6.6 and 26.6). For two odd degrees of freedom start both parameters at 1/2, raise the [second](https://dlmf.nist.gov/8.17.E21) and then the [first](https://dlmf.nist.gov/8.17.E20).

An eligible recorded-decimal check establishes contact only when its p-value rounds to the test level and the represented p-value is within the recheck window. Contact is unresolved. Set the corresponding pointwise endpoint to the null. For neighboring pointwise intervals [invert the central Student probability](#equivalence-within-a-declared-margin-tost) and subtract before rounding. For example, the groups (0.4, 0.5, 0.6), (1.2) and (0.8) give F = 19 on 2 and 2 degrees of freedom on the recorded decimals, exactly p = 0.05.

Curvature projections treat a norm at most 10⁻¹² times the norm of the vector being projected as numerical zero. Saturated screening and the absolute tolerance for canonical curvature use 10⁻¹² times the response RMS about the mean.

Pure error uses the exact represented unit means, not the fitted residual. The residual’s rounding error grows with κ and can appear as replicate variation. Link each unit’s block to its setting and join these links into a spanning forest. Every other unit closes one cycle. The alternating sums of the unit means around these cycles hold all replicate variation, so a large reading at an unrelated setting cannot hide it.

Report zero pure error if every cycle sum is zero. If the decimal zero check applies to the unit means, also report zero when every cycle sum of the recorded means is zero. On the log scale a sum counts as zero up to 10⁻⁴⁰ per unit, because unit means are rounded to 40 places. No other tolerance applies.

Otherwise subtract the setting means from the cycle sums and project them off the blocks. The block and setting layout alone determines the accuracy of this projection. Report RSS as the pure error when the two agree within a factor of `1 ± 10⁻¹²`. The fitted model is part of the pure-error model, so a larger pure error shows that RSS is too small. Report that pure error unchanged and withhold the lack-of-fit and curvature tests.

*Reference cases.* With observations (0, 2) and (2, 4), RSS is 4, residual SD is √2, and the 95% interval for the difference is [−4.08487, 8.08487]. With observations `5 − x² ± 1` at each of −1, 0 and 1, the full quadratic has RSS 6 and residual SD √2. No one-sided upper prediction bound on the nine quarter-step settings passes an upper limit of 6. These results hold after adding 2⁴⁰ to every observation and the limit.

### Sensitivity to entered levels

For an independent fit, check whether using the exact planned levels would change a
term test or a reported comparison. Rebuild the codes for each contributing unit from
its own levels, including levels with the same stored code. Form squares and products
before rounding. Keep the fitted response floor m and the same represented
and eligible recorded readings.

Set a term's `level_sensitive` only if the calculation on the stored rows agrees with the
reported decision and substituting the entered levels changes it. Show a comparison
warning on its main term or block. A change in estimate alone does not trigger a warning.
The diagnostic leaves the original fit, predictions and equivalence verdicts unchanged.

**Exact calculation.** Clear denominators by column and solve the weighted normal
equations at distinct settings by [fraction-free elimination](https://doi.org/10.1090/S0025-5718-1968-0226829-0).
Allow up to 256 distinct settings and 32 columns including the intercept. On each
design let b be the greatest integer bit length after clearing the denominators,
p the number of columns and n the number of units. Require p b ≤ 4,096 and
p² (2b + bit length of n) ≤ 120,000.

- **Residual variance.** Set `residual_level_sensitive` when the reported and stored
  fits have residual variance but the entered residual sum of squares is at most m²
  on the represented or recorded readings. Confirmed replicate variation remains
  positive. Return false for a completed negative check. Omit the field without
  residual variance or when the calculation cannot decide.
- **Type II tests.** Remove all strict multiples of a term before removing the term
  itself. With positive variance evaluate the F tail on the unrounded sums of squares.
  With zero variance apply the [projection thresholds](#response-origin-and-numerical-precision)
  to the difference in residual sums of squares, including the same treatment of large
  interactions, balanced terms and log responses.
- **Comparisons.** Check each reported direction and detection with its original
  reference and adjustment. With positive variance compare each squared change with
  the squared critical value times its variance, repeating the one-column F test for
  pointwise comparisons. Repeat Hsu's comparisons with the original objective.
  With zero variance apply the [tie rules](#contact-and-ties). Read the direction
  before exponentiating a log change.
- **Coincident codes.** Subtract the exact rows of two entered levels
  before evaluating the precision guard or numerical zero threshold. Compute their
  sensitivities on the entered design. Levels with an identical coded row tie, so
  neither rules the other out and neither can be the only best level.
- **Critical values.** The levels leave pointwise and Tukey–Kramer cutoffs unchanged.
  For Dunnett and Hsu, form exact contrast covariances on both designs. Bound the
  change in tail probability by the sum of the absolute angle changes over pairs
  of contrasts divided by π ([Plackett 1954](https://doi.org/10.1093/biomet/41.3-4.351)).
  If P(c) is the probability within the cutoff c on ν degrees of freedom, `P(c)^(-1/ν)`
  is convex in c ([Borell 1975](https://doi.org/10.1007/BF02018814)). Use its chord
  to the Bonferroni cutoff at α/2 to bound the change of the critical value.
- **Recalculation.** Also apply the single-contrast and Bonferroni bounds.
  When these bounds leave a
  decision open, recalculate the critical value on the entered rows with a relative
  allowance of 2⁻²⁰. Above 80 Hsu levels, keep only the two outer bounds.
- **Outliers.** Check residual variance without the reported unit on both designs,
  even when studentization used subtraction. Apply the work limits to the retained settings
  and recompute the response floor on their readings. Set the outlier
  test's `level_sensitive` if the stored residual variance is positive and the entered
  residual variance falls to zero. Return false for a negative check, including when
  the coordinates and products are exact.
- **Deletion coverage.** Omit the field when the deletion check cannot decide.
  Show this uncertainty beside the named unit even when every term and comparison
  was checked. Older saved fits omit both checks.

**Screening positive variances.** Let X be the stored rows, X + E the entered rows in
the same units and X = QR. Estimate an upper bound η on `‖E R⁻¹‖` using 2⁻⁵⁰ times the
largest absolute entry of each affected column for the rounding in a row. For every
subset of columns, the difference of projections has norm at most η when η bounds
this perturbation ([Stewart 1977](https://doi.org/10.1137/1019104)).

Let S be the norm of the centered responses. Allow ηS for movement of the residual
length, 2ηS for a Type II projection and (4η + 3γ)S for a standardized contrast.
Here γ bounds the change of its row relative to its norm after applying the inverse
factor. A contrast turns by at most π/2 times (4η + 3γ).

Include the movement of a comparison cutoff in the allowance. Skip the exact
calculation only where the decisions stay on the same side of their cutoffs and
η ≤ 1/4. Repeat the exact tests if a term sum of squares is subnormal.

**Coverage.** `level_sensitivity_checked` is true when the check covers every term test
and comparison, including when all codes and products are exact. If it is false, an
unmarked term can still depend on rounding. A required solve can exceed the work limits,
lose rank or exceed the reporting range. The check also stops if an exact fit gains
residual variance on the entered levels.

Mark the check incomplete if the replay of
the stored rows disagrees with a reported decision or any comparison is still within
its cutoff allowance. Recalculation shares a separate budget of 3,600 work units
across the variables and excludes methods that need random draws. A confirmed change
can still be shown when another decision is unchecked. Split plots omit this diagnostic.

### Contact and ties

A zero-width interval can touch a limit, and two levels can have equal means. Rounding inside a binary64 solution can create or remove either equality, so a change from g/L to mg/L can reverse the answer. Round the fit once instead.

Keep the fit defined above, with its binary64 model rows and represented unit means. Solve its normal equations exactly, using fraction-free elimination ([Bareiss 1968](https://doi.org/10.1090/S0025-5718-1968-0226829-0)). Average unfixed variables with exact equal weights. Round each log estimate to 40 decimal places, so that log means closer than about 10⁻⁴⁰ count as equal.

**Reported value.** Use the represented mean for predictions, rankings and calibration.
For tie and equivalence checks also solve the same rows with a second response column.
Use the shortest round-trip decimal of a reading only when the last nonzero digit
represents at least one binary64 step. Keep other readings at their represented values.

- **Zero residual variance.** Report the represented mean in margins, cell means, the fitted grid and predictions, and as both ends of their intervals. In a split plot this applies to every mean without error in the strata that it depends on. The usual strict and inclusive comparisons then need no tolerance. A limit equal to the mean fails from either side, and a new run equal to it lies inside. A limit or reading one step away counts as different.
- **Tested settings.** The same fit reports every residual as zero, so its mean at a tested setting is the mean of the units there. Count only the variables in the model when checking a crossing. Average fully crossed levels with equal weight, regardless of the count of units at each setting. In an incomplete crossing, project both factor margins onto their fitted rows, even if a row coincides with a tested midpoint. A fully specified tested setting keeps its observed mean.
- **Planned values.** A planned value stands for its binary64 code in every prediction. When a candidate or stationary coordinate has the code of a fitted level, report that level's planned value. Otherwise report the nearest value at the coarsest decimal place that reproduces the code exactly. This keeps the candidate and its natural setting on the same side of a strict limit.
- **Confirmation means.** Average new runs within units and then across units on the analysis scale. Round the represented mean once, independently of the fitted readings. A new mean is inside when the reported prediction interval contains it, including either endpoint.
- **Best level.** Rank levels by the represented marginal means, before rounding them to binary64. On the log scale, exponentiate the unrounded change and round the ratio once. Tied levels keep design order, so the first is best and the next is the runner-up. Hsu's comparisons take each level's reference from the same ranking.
- **Precision guard.** With positive error variance, evaluate a variable's means exactly if any level can lose digits in a two-part product or if two neighboring estimates lie within the precision guard. The guard obeys the triangle inequality, so it then separates all other pairs too. The guard for a contrast c is 2⁻²⁰ times the largest centered response magnitude times Σⱼ |cⱼ| ‖rowⱼ(R⁻¹)‖, plus four times the sum of input spacings weighted by absolute contrast weights.
- **Contrasts from exact means.** When a contrast's error stratum has zero variance, or the ranking needed exact means, take every contrast of that variable from the same exact means. A tie gives a zero change. The standard error stays that of the contrast's stratum.
- **Ties.** Two levels tie when their represented means are equal. Levels within the precision guard also tie when their represented means, or their recorded means, are equal on the unrounded numeric codes `(x − center) / half_range`. A represented mean of one level never ties with a recorded mean of another. Keep the differences if ties of different kinds link levels that do not all tie with each other, or if a level that ties with neither lies between the two. On the log scale treat means within 10⁻³⁸ as equal here, because unit means are rounded to 40 places.
- **Recorded ties.** A recorded mean can prove a tie only if it rounds within one binary64 step of the represented value, or if it differs from the represented mean by at most `2⁻²⁰ g / s`. Here g is the smallest gap between distinct recorded unit means and s is the number of fitted settings. A change of g in one setting moves the average of all settings by g/s, so this limit is far below any recorded change. It keeps 0.1 + 0.2 − 0.3 equal to 0. Replication changes neither g nor s, so it cannot create or remove a tie.
- **Displayed ties.** A tie sets the contrast and the ranking. It does not change the displayed means, which can then differ by the rounding that the tie ignores.
- **Terms without error.** With a zero error denominator any change is detected, so a term must be zero exactly when its contrasts are. In a complete crossing with equal replication, the Type II sum of squares of a block, categorical factor or two-level factor is `(N / L) Σᵢ (mᵢ − m̄)²`, where mᵢ are its L exact represented means over N units. Report zero if all L levels tie, even if the projection is positive. If they do not all tie and the projection is a numerical zero, report this sum. Other terms keep the [projection checks](#response-origin-and-numerical-precision), because their contrasts do not determine them.
- **Ties beside error.** With positive error variance, do not let a tie or a recorded decimal change a contrast by more than 2⁻²⁰ of its standard error. Term tests, contrasts and equivalence tests then describe the same represented change. A mean is reported as zero under the same limit, relative to its half-width.
- **Effect of a tie.** A tie has a change of zero and is not detected. Without residual variance, tied levels have the same Hsu call. With positive variance, their comparisons against a third level can have different standard errors and different calls. Levels one reading step apart do not tie, even if their averages round to the same number.
- **Ties by rounding.** A fit reported without error can still have an exact residual that is not zero, for example when a reading of one third is rounded. If exact sums of squares prove that neither the represented nor the recorded readings fit exactly, levels also tie when the [numerical zero check](#response-origin-and-numerical-precision) applies to their fitted contrast. Without that proof keep the difference, subject to the large-model limit below. All levels joined by ties share one mean, so the order of any three levels is consistent.
- **Fitted grid.** Space 25 settings evenly over each fitted range in planned units and round each one to binary64 for display. If exactly one planned level rounds to a displayed setting, keep that level's code. Otherwise code the shortest round-trip decimal of the displayed setting as in a named prediction. When several levels share the display value, this selects the exact decimal match if there is one. Leave the estimate blank if that decimal falls outside the fitted range, even when its code rounds to a fitted endpoint.
- **Block spread.** Take the range of the direct contrasts against the first block, including zero for that block. Compare this range to the residual SD on the analysis scale. Report the difference on the raw scale and exponentiate the range to report a ratio on the log scale.
- **Large models.** Without residual variation, use the observed unit means for a tested setting and for an average over a complete crossing of tested settings. The solve limit admits about 35 continuous columns or 110 indicator columns. Above that limit keep both parts of each weight and coefficient. When a contrast has no error or a mean or contrast is within the precision guard, refine against the exact defect of the stored rows and keep every correction through the final dot product. This includes a setting whose code is one step from a tested code, and a block average if any block omits the setting.
- **Ties above the solve limit.** For a refined contrast without residual variance and without proof of a rounding tie, limit the zero threshold to twice the norm of the refined residual times `Σⱼ |cⱼ| ‖rowⱼ(R⁻¹)‖`. The scale of the raw observations can otherwise erase the entire difference.
- **Projection of a complete crossing.** Above that limit, two kinds of complete crossing still give exact means. A model with one column per setting fits the mean of each setting, so average those means equally. With equal replication the residuals add up to zero over any rows that an indicator in the model selects. The equal average over a level is then the fitted mean of a modeled categorical or two-level factor, or of a modeled pair of them. Check the number of contrasts against the output limit before solving.

Between tested settings, and in averages over another factor, a rounded code can put the reported mean one step from the value on the planned decimals. Where effects cancel, the difference can be several steps. With positive residual variance, endpoints keep their binary64 rounding unless the mean was evaluated exactly. Saved confirmations keep the interval reported when they were committed.

*Reference cases.* Cross 19 categories with numeric levels 0, 1 and 5 in a model with their interaction. At each numeric level let the first category have readings ±⅛, the second two readings of ¼ and every other category two readings of 2¹⁶⁰. The residual sum of squares is 6/64 in either row order. If category is a whole-plot factor with two plots per category and each plot holds one replicate across the three numeric levels, this is the whole-plot sum of squares.

Cross categories 0 to 18 with numeric levels -1, 0.2 and 1 in a model with their interaction, but omit category 18 at 0.2. Take one reading at each setting: 1 in category 1, 0 in category 2 and 2 in every other category. The system is above the limit for large models. Category 2 predicts exactly 0 at every tested level and fails a lower limit of 0. The omitted setting keeps its binary64 prediction near 2.

On the log scale, readings 5, 5 and 10, 10 give the second level a mean of 10. Limits of 10 fail from either side and a new run of 10 is inside, in every unit from 10⁻⁶ to 10⁶. An upper limit one step above 10 passes. Raw means 4.1, 3.4 and 2 at settings 1, 2 and 4 predict 2.6999999999999997 at setting 3. A new reading of 2.7 lies one step above that interval.

Raw readings (1.2, 1.4), (1.3, 1.3) and (1, 1.1) tie the first two levels, and the first is best in every unit. Stored readings 10¹⁷ + 16 and −10¹⁷ average 8, which ranks below 9, although the first prints as 1.0000000000000002 × 10¹⁷. Readings −1, 0 and −4 at settings 0, 1 and 3 give a quadratic peak of 0 at setting 1, which passes a lower limit of −10⁻³⁴. Readings 8, 4, 0 and −2 at settings 2, 4, 6 and 7 give a mean of 0 at setting 6, which fails a limit of 0 from either side.

Level `lo` has readings −10¹⁶ and 1 at settings −1 and 0. Level `hi` has readings −10¹⁶ + 100, 100 and 10¹⁶ + 100 at −1, 0 and 1. The additive fit gives marginal means of 0.6 and 100. The reading of 1 is not the margin of `lo`, because setting 1 was not tested there. Readings −10¹⁶, 0 and 2 × 10¹⁶ at settings 1, 2 and 4 give a quadratic grid value of 0 at the displayed setting 2. Readings 1, 2 and 2 at settings 0, 0.9999999999999999 and 1 tie the last two levels, and Hsu's call for each is `could_be_best`.

With duplicate readings of 10, 20 and 30 at 1, 1.0000000000000001 and 1.00000000000001, the quadratic grid and named prediction both give 10 at 1.0. With duplicate readings of 0 and 2⁵⁴ at two levels in the first block and 1 at the first level in the second block, both block margins round to 2⁵³. The additive block spread is 1.

Take a 3 × 2 interaction with readings ±1/64 at the first level of B. Its second level has pairs of 2⁵⁴, −2⁵⁴ and −3. The equally weighted effect of B is −1 with a standard error of 0.00902 in any level order. It is detected and is not equivalent within ±0.5, for independent units and for a split plot with A between whole plots. With 0 in place of −3 the effect is 0 and is not detected.

In a 3 × 3 interaction with duplicate readings 1, 2 and 3, raise the 3 by one binary64 step in the second level of A and by two steps in the third. All three means of A print as 2 or 2.0000000000000004. The third is `best` and the other two are `not_best`.

The same steps in the last level of an 11-level B keep that ranking, although the model has 33 columns.

Readings of 10¹⁷ + 100 are stored as 10¹⁷ + 96. Take two replicates of a 2 × 2 interaction with ±0.125 and 100 at level 0 of A, and 10¹⁷ + 100 and −10¹⁷ at level 1. The stored means are 50 and 48, but the recorded decimals average 50 at both levels. Level 1 has the lower mean, the change of −2 is detected with F = 1024, and it is not equivalent within ±1. The same holds with 66 replicates and in a split plot with A between plots.

Without the ±0.125, the change is also −2 at every number of replicates. With n replicates the term for A is 4n. The recorded change is 0, so equivalence within ±1 has contact with p = 0.5. Replace the readings of A by (10¹⁷ + 100, 0) and (10¹⁷, 100). The decimals then move each mean by at most one step, so the two levels tie and the term is 0 at any n. The stored change of 2 still has contact.

Take a 2 × 3 interaction with duplicate readings (10¹⁷ + 100, −8 × 10¹⁶, 1) and (10¹⁷ + 100, −8 × 10¹⁶, 2). The decimals move the first mean by one step and the second by two steps. The change from the first level to the second is +1/3 on both kinds of reading. The second level is best, and the change is equivalent within ±0.5.

### Selected model terms

The [analysis plan](analysis-plan.md) can restrict the fit to selected factors and, for a two-factor model, a single pair. Keep all selected main effects in design order. Use the same products, squares and Type II tests as for the complete model family. This follows the model hierarchy principle in Montgomery, *Design and Analysis of Experiments*, 8th edition, chapters 6 and 8. Terms chosen after inspecting results are exploratory and need independent confirmation.

Use the original design to identify the layout and factor codings. Only modeled factors contribute margins, cell means, contrasts, interaction grids and canonical analysis. An equivalence target for an excluded factor has no result. Balanced split plots require all active factors (`split_plot_requires_all_factors`).

After checking the selected columns for estimability, test for exact confounding with excluded main effects on the contributing units. Center each varying excluded main-effect column and scale it to unit length. Compare the rank after projecting out the intercept and blocks with the rank after projecting out the whole fitted model. Following Golub and Van Loan (section 5.4.1), count singular values above a fixed threshold, here 10⁻¹². A rank drop means some combination of excluded main effects is indistinguishable from fitted effects (`omitted_factor_confounded`).

The refusal names factors with a component in the lost row space. Project the retained right singular vectors of the block-adjusted columns off the row space remaining after fitting. Include a factor when any of its columns has a residual norm above 10⁻¹². Constants and dependencies confined to blocks or excluded factors do not prevent inference.

For a subset, apply the same confounding check to the suggested interaction or quadratic model on the planned units before looking at response availability. If the check fails, suggest main effects. A requested model stays fixed. Confounding that appears only on the contributing units still refuses.

`EffectsFit.factors` lists fitted factors in design order. Cell levels follow the categorical factors in that list. For a subset, `setting_factors` gives the complete design order for `design_points.levels` and `design_points.coded`. Otherwise, these arrays follow `factors`. Factor codings and numeric units cover the complete setting in both live and retained fits.

Keep complete planned settings for admission, replicate groups, pure error, support and confirmation groups. Named predictions and equipment checks still require every factor. Unmodeled settings can change support without changing the estimate. A subset has no automatic candidate search (`exploratory_model`) or fitted display grid. A supplied equipment grid for a full quadratic must specify every axis, including those outside the model.

A subset prediction tracks its own response inputs. The equipment check also tracks the results of all limited responses. Manual checks use the limited response IDs and verify each result against its own displayed digest.

*Reference cases.* On the definitive screening designs G and G2, a full quadratic in A, C and D has residual sums of squares 0.0094456 on 3 degrees of freedom and 0.01210517 on 5 degrees of freedom, respectively. In a replicated half fraction with signed columns C = AB, Effects refuses to fit A, B and AB because C and AB cannot be separated. In the half fraction D = ABC, the same model reports the omitted CD interaction exactly confounded with AB, with coefficient shift +1.

### Factor coding and design suggestion

An [analysis plan](analysis-plan.md) can set `effects_model` (`main_effects`, `two_factor_interactions`, or `full_quadratic`) and per-factor `factor_codings` (`number` or `categories`).

- **Default coding (`numeric_coding_from_design:v2`):** declared numeric factors code as `number` in central composite, Box–Behnken, and definitive screening designs, or when they have exactly two distinct non-center levels. Numeric coding also applies when categorical coding lacks rank or degrees of freedom on non-crossed levels. Multilevel dose series and complete 3 × 3 grids default to `categories`.
- **Numeric scaling:** `(x − center) / half_range`, computed exactly from the decimals and rounded once to binary64, ties to even. Fitted levels, predictions and equipment settings share this rounding, so one decimal has one coordinate. In central composite designs, factorial points define `±1` and axial points sit at `±α`, following Myers, Montgomery, and Anderson-Cook, [*Response Surface Methodology*, 3rd ed., Chapter 7](https://toc.library.ethz.ch/objects/pdf/e01_978-0-470-17446-3_01.pdf). In other designs, the minimum and maximum admitted planned levels define the bounds.
- **Default model (`effects_terms_suggested_from_design:v5`):** suggests `full_quadratic` for estimable central composite and Box–Behnken designs (`supports_full_quadratic`), `main_effects` for definitive screening designs or designs where two-factor interactions lack rank or residual degrees of freedom (`screening_design`), and `two_factor_interactions` otherwise (`supports_two_factor_interactions`). Missing values can step a suggested model down (`full_quadratic` → `two_factor_interactions` → `main_effects`), whereas an explicitly requested unfittable model refuses.

## Saturated two-level screening (Lenth's method)

An `exploratory` screening fit runs when a full-rank model has zero residual degrees of freedom, every factor has two levels, and at least `m = 7` effects exist. The Gram matrix of `±1` effect columns (adjusted for intercept and blocks) must equal a positive multiple of the identity within relative tolerance `10⁻¹²`. Calculations follow [Lenth (1989), *Technometrics* 31:469–473](https://stat.cmu.edu/technometrics/80-89/VOL-31-04/v3104469.pdf):

```text
s₀  = 1.5 × median(|c|)
PSE = 1.5 × median(|c| for |c| < 2.5 · s₀)      (0 if s₀ = 0)
d   = m / 3
ME  = t(1 − α/2, d) × PSE
SME = t(γ, d) × PSE,     γ = (1 + (1 − α)^(1/m)) / 2
```

Half-normal plotting positions follow [Daniel (1959)](https://doi.org/10.1080/00401706.1959.10489866): `Φ⁻¹(0.5 + 0.5 × (i − 0.5) / m)` for the `i`-th smallest `|c|`. On the log scale, signed contrasts, `PSE`, `ME`, and `SME` are also exponentiated as ratios.

*External reference.* Lenth (1989), Example IV, Tables 2–3: `PSE = 0.114`, `ME = 0.29`, `SME = 0.60`.

## Balanced split-plot analysis

When active factors declare `whole_plot` and `sub_plot` strata in the analysis plan and admitted units carry whole-plot labels, Effects fits a balanced split-plot model. The method follows [Jones and Nachtsheim (2009), *Journal of Quality Technology* 41(4):340–361](https://doi.org/10.1080/00224065.2009.11917790) and Montgomery, *Design and Analysis of Experiments*, 8th ed., Chapter 14.

- **Balance requirement:** each whole plot holds one whole-plot factor combination; whole-plot combinations replicate equally; every plot contains the same balanced complete factorial of sub-plot levels; all units have responses; no additive blocks coexist. Violations return `split_plot_*` refusals (`split_plot_whole_factor_varies`, `split_plot_unequal_size`, `split_plot_missing_unit`, `split_plot_factor_strata`, `split_plot_with_blocks`, `split_plot_unbalanced_treatments`, `split_plot_no_error_df`, `split_plot_quadratic_not_estimable`).
- **Stratum error decomposition:** residuals project onto whole-plot means (`SS_WP`, `df_WP = n_plots − rank_WP`) and within-plot deviations (`SS_SP`, remaining `df`). Whole-plot-only terms test against `MS_WP`; all other terms test against `MS_SP`. Means that depend on [both strata](#response-origin-and-numerical-precision) use [Satterthwaite (1946)](https://pubmed.ncbi.nlm.nih.gov/20287815/) approximate degrees of freedom. Candidate search, named prediction, and independent-unit fit checks are unavailable for split plots.

*Reference case.* Two whole plots per `A` level and one unit at each `B` level per plot give `SS_A = 18`, `SS_B = 8`, `SS_AB = 0.5`, `SS_WP = 4.5` (`df = 2`), and `SS_SP = 0.5` (`df = 2`). Split-plot `F` statistics are `F_A = 8`, `F_B = 32`, `F_AB = 2` (`SE_A = 1.0607`, `SE_B = 0.3536`), whereas an independent-unit fit gives `F_A = 14.4` and `F_B = 6.4`, reversing both detection calls at 5%.

With two whole plots at each of two `A` levels, readings `1 + A ± 2⁴⁴` that alternate in sign across plots and `B` give plot means of exactly 1 or 2. The means of `A` are 1 and 2 with intervals of zero width. Each mean of `B` is 1.5 with a half-width of 5.35 × 10¹³.

With `B` at 0, 1, 2 and 5 as a number and readings `1 + A + (B − 2)(2⁴⁵ ± 1)`, setting 2 is the average of `B`. Its mean is 1.5 with an interval of zero width, although its code of −0.2 is rounded. With `A` at 0, 1, 2 and 5 as a number and readings `1 + (A − 2) 2⁴⁵ ± 1` whose signs cancel within plots, the mean at `A` = 2 is 1.

## Inference, diagnostics, and multiple comparisons

- **Type II ANOVA:** each term's sum of squares is the reduction in residual sum of squares when the term is added to a model that excludes that term and its higher-order multiples, following [Langsrud (2003)](https://doi.org/10.1023/A:1023260610025). For groups (−2⁻⁵¹⁵, 2⁻⁵¹⁵) and (1, 1), the error mean square is 2⁻¹⁰³⁰. The term has F = 2¹⁰³⁰, which exceeds binary64 and gives `non_finite_response`.
- **Fit checks:**
  - **Pure error (`SS_PE`, `df_PE`):** residual sum of squares from additive blocks plus one mean per distinct fitted design point, under the [numerical precision convention](#response-origin-and-numerical-precision). `df_PE = units − settings − blocks + connected groups`, where a group contains the blocks and settings joined by units.
  - **Lack of fit:** `SS_LOF = RSS − SS_PE` tested by `F = MS_LOF / MS_PE` (`lack_of_fit_resolved` warning if `p < α`). Compute F and its p-value from the unrounded ratio. An F beyond the binary64 range is null, and its p-value and warning remain.
  - **Curvature:** for two-level numeric designs with center runs, tests the extra sum of squares from adding a center indicator against `MS_PE` (`curvature_resolved` warning if `p < α`).
- **Outlier test:** externally studentized residual `t = r √((ν − 1) / (ν − r²))` where `r = e / (s √(1 − h))` (defined for `h < 1 − 10⁻⁹`), reporting the maximum `|t|` with Bonferroni-adjusted `p = min(1, m · p)` over `m` units with defined residuals. Flagged units remain in the fit.
- **Zero residual variance:** the read reports null `F` and no standardized residuals under the [numerical precision convention](#response-origin-and-numerical-precision).
- **Estimated marginal means:** cell means, interaction means, and factor margins average over all other factors and blocks with equal grid weight, following [Searle, Speed, and Milliken (1980)](https://doi.org/10.1080/00031305.1980.10483031). On the `log` scale, means back-transform to geometric means and contrasts back-transform to ratios.
- **Omitted interaction aliases:** main-effects, single-pair and subset fits report signed Pearson `r` (ignoring `|r| ≤ 10⁻¹²`) between omitted interaction columns and retained factor terms, plus exact aliases among omitted interactions. Include omitted pairs involving excluded factors. The read identifies which units contributed to each response. When that set differs from the admitted plan, it also reports the planned diagnostics.
- **Conditional aliasing:** for model columns X (including intercept and blocks) and omitted columns Z, the alias matrix solves XH ≈ Z by least squares. Each coefficient of H gives the change in a fitted coefficient per unit of the omitted term on the model scale. Subset fits with residual degrees of freedom report projections for excluded main effects in `omitted_main_effects`, alongside those for omitted interactions. See Montgomery, *Design and Analysis of Experiments*, 8th edition, Chapter 8 (alias structure).
  - Retain numeric codes and block indicators. For each of the K − 1 nonreference levels of a categorical factor use K times its indicator minus one, giving ±1 for two levels. Use the same coding for X, excluded main effects and products in Z. A categorical level comparison with the first level shifts by K times its row of H per unit of omitted coefficient. These contrasts leave the fitted regression unchanged.
  - Include all selected products and squares in X and exclude them from Z. A shift of a fitted interaction names its second factor in `second_factor` and any categorical level of that factor in `second_level`. A square names the same factor twice.
  - When X includes squares, project the squared code of each excluded numeric factor with at least three planned levels. Report these in `omitted_squares` on the same fitted and planned rows as the main effects. The shifts are per unit of the omitted square coefficient. They leave estimation, refusals and model suggestions unchanged.
  - On the twelve edge midpoints of a three-factor Box–Behnken design, C² = 2 − A² − B². A quadratic in A and B absorbs one unit of C² as +2 on the intercept and −1 on each square. Adding a center breaks the exact dependency.
  - A singular value at or below the largest times machine epsilon times the larger dimension prevents a unique projection. Report exact confounding when the residual norm is at most 10⁻¹² times the omitted column norm.
- **Interpretation:** a zero pairwise correlation does not preclude a shift. In a 12-run Plackett–Burman design using the first eight factors, omitting responses 4 and 11 can leave r = 0 and a shift of −1/3 for the third coefficient from the second-by-third interaction.

### Multiple-comparison families and power

Effects resolves the [comparison control](analysis-plan.md#comparison-control)
separately for each factor. A factor with missing or conflicting planned
values across control units has no control comparison. A shared value on
another factor still applies. When the control changes after publication,
the new analysis plan revision links to the prior Effects outcomes.

Two-level factors and block contrasts use pointwise Student's `t` intervals. For factors with more than two levels, the comparison family follows the experimental question:

- **Declared control → Dunnett comparisons with the control** ([Dunnett 1955](https://doi.org/10.1080/01621459.1955.10501294)): use the two-sided maximum `|t|` quantile. For a maximizing or minimizing objective, Effects adds a Tukey–Kramer best-against-runner-up comparison if neither the best nor the runner-up is the control. When both comparisons are present, the control comparison leads if the primary question is `difference_from_control`. Otherwise (`best_condition` or unset), the best-against-runner-up comparison leads.
- **Optimizing without control or response limits → Hsu's comparisons with the best (MCB)** ([Hsu 1984](https://doi.org/10.1214/aos/1176346732), [Edwards and Hsu 1983](https://doi.org/10.1080/01621459.1983.10477047)): constrained simultaneous intervals using candidate-specific one-sided Dunnett critical values. Each level `μ_i` compares against `max_{j≠i} μ_j` when maximizing and against `min_{j≠i} μ_j` when minimizing. Every interval is clipped to include zero. When maximizing, a level is `best` if only its lower endpoint is zero, `not_best` if only its upper endpoint is zero, and `could_be_best` otherwise; minimizing swaps the endpoints. Detection threshold and detectable effect remain `null`.
- **All other cases → Tukey–Kramer comparisons for all pairs** ([Kramer 1956](https://doi.org/10.2307/3001469)): studentized range quantile divided by `√2`. For maximizing or minimizing with response limits and no control, Effects computes the intervals for all pairs over every level before limits apply.

For an optimizing response with a declared limit, keep all levels in the comparison
family. Apply the limit only to the [ranking of observed levels](#contact-and-ties).
Use the [one-unit prediction bounds](#prediction-and-confirmation-rules) of that
response at each distinct fitted setting in its execution block (Montgomery, Peck,
and Vining, chapter 3). A marginal mean can average several different settings.

For each modeled factor, `ranking_limits` reports a level as `fail` if every
observed setting at that level fails and `pass` if all pass. Mixed verdicts or
unavailable predictions, including split plots, give `unknown`. Keep unknown
levels in the ranking and label them in the table. Remove only failing levels,
regardless of whether the plan constrains candidate search.

With one eligible level, report it in `best_levels` with reason
`one_eligible_level` in the ranking.
With none, omit that factor from `best_levels` and report `all_levels_failed`.
In both cases the factor has no best-against-runner-up comparison.

For example, cross recipes A, B and C with two feeds. At the first feed, take
two readings per recipe at 4, 8 and 12 respectively, each ±0.1. Add 0.25 at the
second feed.

When maximizing with an upper limit of 10, B leads A and C fails.
All three recipe pairs keep their Tukey–Kramer intervals. At 8.1 the verdict
for B is unknown and B still leads A. At 1 no recipe remains.

When the residual standard deviation is zero, pointwise intervals replace Dunnett and Tukey–Kramer intervals. Hsu's MCB uses zero critical values in that case.

Two levels can have identical fitted rows and zero contrast variance even with residual
noise. A pair tied in this way stays in contention unless some other level rules it out.
Each can tie for best and neither can win alone. A zero endpoint caused only by this
tie gives `could_be_best`.

Detection threshold is `c · SE`; an effect is **Detected** when `|estimate| > c · SE`. Detectable effect is `δ · SE` solving for the pinned power under the noncentral `t` distribution at the observed residual noise `s` (labeled as retrospective, not a planning power guarantee). Per-response comparison compute is bounded to `3,600` work units (`comparison_family_too_large` if exceeded).

### Dunnett critical values

Use the same family quantile for all its endpoints and decisions. Perfectly correlated contrasts reduce to a single one- or two-sided `t` quantile according to their signs. Two contrasts use angular integration to resolve small overlaps between nearly opposite directions. Larger product-form families use fixed quadrature over the common normal and chi variates.

For the remaining calculations, round the correlation matrix to 14 decimal places and retain eigenvalues above `10⁻¹² λ_max` to determine numerical rank. For numerical rank one, use the signs of the retained loadings to apply the same single-statistic rule.

- **Rank two.** Use the projected contrast directions on the unit circle, including their opposites for two-sided comparisons. Split each circular gap at its midpoint so the closest direction gives the maximum. At angular distance `θ` from that direction, the statistic is `R cos θ` with `R² / 2 ∼ F(2, ν)` for residual degrees of freedom `ν`. Integrate its tail over the uniform angle, splitting at `π/2` where the sign changes ([Liu et al. 2013](https://doi.org/10.1016/j.csda.2012.06.007)).
- **Three full-rank contrasts.** Vary the pair correlation `r` with largest magnitude while holding the other two, `x` and `y`, fixed. Write `r = xy + √((1 − x²)(1 − y²)) cos θ`. Start with the planar probability at the nearer endpoint (`θ = 0` or `π`). Integrate the trivariate `t` correlation derivative ([Genz 2004](https://doi.org/10.1023/B:STCO.0000035304.20635.31)) from there to the fitted correlation. For two-sided intervals subtract the opposite-sign boundary contributions from the equal-sign contributions.
- **Four or five full-rank contrasts.** Use the correlation path below to reduce the dimension by two at each step.
- **Six or seven full-rank contrasts.** Use quadrature for independent groups of product-form normal numerators or for two common normals under the conditions below. If neither applies, use the scrambled Sobol rule below when `λ_min / λ_max ≤ 10⁻¹⁰`. Otherwise use seeded multivariate `t` integration with 50,000 points.
- **Other families.** Use `2¹⁸` scrambled Sobol draws (`seed = 0`) on the retained directions ([Edwards and Berry 1987](https://doi.org/10.2307/2531545)).

The planar and trivariate calculations use 128-point Gauss–Legendre quadrature. For numerical inversion, extend the Bonferroni upper bracket by `10⁻⁸` because nearly opposite one-sided contrasts can attain the bound to rounding precision. This margin applies only to the root search.

Hsu uses separate critical values for rank-one and rank-two controls at any level count within budget. It also evaluates other controls separately through eight levels when affordable. Otherwise the remaining controls share a simulation of the level means. Collinear and product-form families always use their individual calculations.

Each distinct family counts once per response, including cache hits. With `d` nonzero contrasts, the charge for integration over projected directions is `2 + ⌈m/16⌉ + ⌊d³/10⁶⌋` units, where `m = d` for one-sided and `2d` for two-sided comparisons. The linear term accounts for the angular intervals and the cubic term for the eigendecomposition. A shared simulation costs `256 + k²` for `k` levels.

Full-rank integration costs depend on the number of signed boundary terms. Splitting independent groups or using Sobol draws near rank loss retains the charge for the whole family.

| Contrasts | One-sided units | Two-sided units |
| --- | ---: | ---: |
| 3 | 3 | 4 |
| 4 | 100 | 180 |
| 5 | 180 | 390 |
| 6 or 7 | `250 + 28d` | `250 + 28d` |

*Reference case.* For levels A, B, C and D with counts (1, 1), (1, 0), (0, 1) and (2, 2) across two additive blocks, compare B, C and D with A. The standardized normal numerators have the representation `((Z + 2U)/√5, (Z + 2V)/√5, Z)` with independent standard normals. Conditioning on `Z` and the independent denominator `χ₃/√3` gives 95% critical values 4.32846584657 (two-sided) and 3.36274184136 (one-sided). With residual sum of squares 4, multiplying by the B versus A standard error `√(20/9)` gives a Dunnett half-width of 6.45249591414 and a Hsu adjustment of 5.01287956538 for candidate A.

#### Correlation path

Use Plackett (1954), *A Reduction Formula for Normal Multivariate Integrals*, Biometrika 41, 351–360, conditional on the residual scale `χ_ν / √ν`. For correlation matrix `R`, integrate the derivative of the box probability along `(1 − s)I + sR` from `s = 0` to `s = 1`. Independent normal numerators at the start still share the same denominator.

For each pair `i,j`, multiply the bivariate density at the boundary by `Rᵢⱼ` and the conditional probability of the remaining box. Subtract opposite-sign corners and add equal-sign corners. Standardize the conditional bounds using the Schur complement. Repeat this reduction once more.

For a pair of boundary coefficients `a,b` multiplying the critical value `c`, add `(a + b)² / (2 + 2sRᵢⱼ) + (a − b)² / (2 − 2sRᵢⱼ)` to the accumulated quadratic form `Q`. Integrating the density factors over the chi scale multiplies the remaining probability by `D^(−ν/2)` and replaces `c` by `c/√D`, where `D = 1 + c²Q/ν`. The conditional normal calculation adds no powers of the chi variate, so the degrees of freedom stay fixed.

Use `s = 1 − u⁶` on the first path and `s = 1 − u⁴` on the second to concentrate nodes near small eigenvalues. Four contrasts use Gauss–Legendre orders 72 and 48. Five use 48 and 24 for a one-sided family or 40 and 20 for a two-sided family. The independent terms use 96 chi nodes at the root and 80 after the first reduction. For the final univariate terms interpolate the Student CDF at `tan θ` with a cubic spline on 4,096 equal intervals over `[−π/2, π/2]`.

*Reference case.* Consider five groups with a common fitted slope and covariate centers 0, −90, −30, 30 and 90. Each group has observations at offsets −1, 0 and 1. For comparisons against the first group with nine residual degrees of freedom, conditioning on the control mean, slope error and residual scale gives 95% critical values 2.30006876 (one-sided) and 2.34708578 (two-sided).

#### Independent groups of normal numerators

For six or seven full-rank contrasts, link each pair with a nonzero correlation after rounding. If the graph is disconnected and every component has product form, each component has a separate common normal. At each chi quadrature node, integrate each component's box probability over its own common normal with the product rule. Multiply these probabilities **before** integrating over the chi variate. The common residual scale makes the resulting `t` statistics dependent even across groups.

*Reference case.* A control appears once in each of two blocks. Each of seven other levels has `r` replicates in a single block, with three levels in one block and four in the other. Against the control the correlations are `r/(r+1)` within a block and zero across blocks. Conditioning on the two independent control errors and the common residual scale with `7(r−1)` degrees of freedom gives the following 95% critical values.

| Replicates | One-sided | Two-sided |
| --- | ---: | ---: |
| 2 | 2.92337914094 | 3.40991785720 |
| 3 | 2.56444171549 | 2.92911609288 |

#### Two common normals

For six or seven contrasts, seek `R = BBᵀ + diag(1 − ‖Bᵢ‖²)` with two columns in `B`. For each row `i`, choose disjoint row pairs `J,K` excluding `i` that maximize `|det R[J,K]|`. When the two pairs span the plane, `R[i,K] R[J,K]⁻¹ R[J,i]` gives `‖Bᵢ‖²`. Require each determinant magnitude above `10⁻¹²`, reconstruction within `10⁻¹²` per entry and positive residual standard deviations `σᵢ = √(1 − ‖Bᵢ‖²)`.

Condition on both common normals and the chi denominator. For row norms at most 0.85, integrate the product of the remaining univariate normal probabilities with 64 Gauss–Hermite nodes on each normal axis and 48 Gauss–Legendre nodes on the chi axis.

For larger row norms, first try rotating the common normals to the principal axes of `BᵀB`. Require eigenvalues separated by more than `10⁻¹²`. For each row, require the absolute loadings on the major and minor axes to be at most `128σᵢ` and `1.1σᵢ`, respectively. If these conditions fail and the largest row norm is at most 0.95, use the original axes with 96 Gauss–Hermite nodes each and 48 chi nodes. For larger norms that fail these conditions use the eigenvalue ratio rule above.

When the rotation qualifies, use 32 Gauss–Hermite nodes on the minor axis and 40 Gauss–Legendre nodes on the chi axis. The major axis uses nine Gauss–Legendre nodes per panel. Split ten equal panels at the signed normal cutoffs for loadings of magnitude above 0.85. From each such cutoff add offsets in both directions starting at the smallest `σᵢ / |loadingᵢ|` among these rows and multiplying by four until the offset reaches or exceeds two. The major-axis loading bound limits the calculation to 32 panels.

*Reference case.* Fit a common slope with one control observation at zero and three observations per other level at offsets −1, 0 and 1 from centers `x = (−3, −3, −3, 3, 3, 3, 0)`. The covariance of the comparisons in residual variance units is `I/3 + 11ᵀ + xxᵀ/14`, with `1` the vector of ones. Conditioning directly on the control error, slope error and residual scale with 13 degrees of freedom gives 95% critical values 2.51733700797 (one-sided) and 2.90474760077 (two-sided).

#### Near rank loss with six or seven contrasts

SciPy's multivariate `t` integration can discard a conditional variance at its Cholesky tolerance of `10⁻¹⁰`. The resulting probability can miss the target even at the Bonferroni upper bound. The Sobol rule keeps all directions above the separate numerical rank cutoff of `10⁻¹² λ_max`.

*Reference cases.* Fit categorical groups and a common numeric slope without interaction. Group `i` has `nᵢ` observations at `xᵢ + j` for `j = 0, …, nᵢ − 1`. The table gives 95% critical values for Hsu with the first group (`a`) as candidate and Dunnett with `a` as control.

| Counts | Starting values | Residual df | Hsu (one-sided) | Dunnett (two-sided) |
| --- | --- | ---: | ---: | ---: |
| 3, 3, 2, 1, 3, 3, 3, 3 | 268154, 313648, 279763, −159284, 23521, −49734, 536572, 53909 | 12 | 2.1788888 | 2.1789630 |
| 2, 2, 2, 1, 1, 4, 1, 1 | 215998, −52483, −92624, 269255, −97974, −57340, 3658, 48325 | 5 | 2.5705917 | 2.5706333 |
| 2, 2, 2, 1, 1, 4, 1 | 215998, −52483, −92624, 269255, −97974, −57340, 3658 | 5 | 2.5705892 | 2.5706300 |

To reproduce the reference, set `mᵢ = xᵢ + (nᵢ − 1)/2`, `S = Σᵢ nᵢ(nᵢ² − 1)/12` and `bᵢ = (mᵢ − mₐ)/√S`. With independent standard normals, the numerator for group `i` is `Zᵢ/√nᵢ − Zₐ/√nₐ + bᵢW`. Divide by `√(1/nᵢ + 1/nₐ + bᵢ²)` and the shared independent scale `χ_ν/√ν`. Condition on `Zₐ`, `W` and the scale, multiply the remaining univariate normal probabilities, then integrate and solve for coverage 0.95.

The tests allow absolute quantile error 0.002 for these cases. Fixed quadrature orders and simulation sizes give no uniform error guarantee. Numerical error can change a decision near its threshold, particularly with small eigenvalues or when a family requires simulation.

### Equivalence within a declared margin (TOST)

For each declared [equivalence target](analysis-plan.md), `tost_interval:v3` computes the marginal contrast and pointwise `1 − 2α` interval (90% at `α = 0.05`) plus the maximum of the two one-sided `p`-values. On `log` responses, bounds and intervals are ratios. The verdict is `equivalent` when both endpoints lie strictly inside the declared bounds and `not_shown_equivalent` otherwise.

The estimate, standard error and endpoints come from the fit to the represented readings. The verdict must agree with the numbers shown, so require strict inclusion of the endpoints as reported in binary64. An endpoint that rounds onto its bound is not inside, even when the unrounded value would be.

**Positive standard error.** The two one-sided tests ([Schuirmann 1987](https://doi.org/10.1007/BF01068419)) use the represented fit alone. Within rounding of a bound, the `p`-value can fall just below α while the verdict is `not_shown_equivalent`. The verdict follows the endpoints. Testing the reciprocal ratio against reciprocal bounds can differ within the same rounding.

For independent fits and split-plot strata within the rational calculation budget above, compute the contrast and squared standard error from the same exact normal equations as the pointwise check. Subtract the marginal rows with exact equal weights. Subtract raw bounds from the contrast as fractions before dividing by the standard error.

Invert the central Student probability by Newton iteration starting from the binary64 quantile. Begin with 50 decimal digits and double the precision up to 1,600 digits when cancellation leaves fewer than 25 digits in an endpoint or the working precision cannot separate it from a binary64 midpoint. With two error degrees of freedom and central probability q, the squared quantile is 2q²/(1 − q²). Use exact rational endpoints whenever this gives a rational half-width. Round the endpoint once on the reported scale, taking the even neighbor at an exact midpoint.

If Effects reports a change of zero inside the interval, show it as the estimate (ratio 1 on the log scale). The endpoints and tests retain the unrounded contrast.

For odd error degrees of freedom evaluate `I_z(1/2,1/2) = 2 asin(√z)/π` by half angles and the [arctangent series](https://dlmf.nist.gov/4.24.E3). Raise the second parameter using [NIST DLMF 8.17.21](https://dlmf.nist.gov/8.17.E21). Recheck the larger one-sided tail with this central probability calculation when it is within 2⁻²⁰ relative to α.

Above the elimination limit use the same strict comparisons at both ends of each numerical bound. Withhold the test if positive residual variance, an endpoint or the verdict remains undecided at the work limit.

**Zero standard error.** The interval is a single point, so rounding alone can decide the verdict. Binary64 stores 7.1 − 7.0 just below 0.1 and 3.1 − 3.0 just above it. Calculate the same contrast a second time from the [recorded decimals](#contact-and-ties), and round it to binary64 once. The recorded change is not reported, and it can only withhold equivalence.

- **Contact.** The change touches a bound when the bound equals the represented change, equals the recorded change or lies between them. For ratios, exponentiate before rounding. Two adjacent ratios can have the same binary64 logarithm. The verdict is `not_shown_equivalent` with `p = 0.5`, the value of the one-sided test at its bound.
- **No contact.** A change strictly inside both bounds is `equivalent` with `p = 0`. A change outside gives `p = 1`.
- **Unresolved digits.** Apply the [recording rule](#contact-and-ties) to each reading. When neighboring decimals share the same stored number ([Goldberg 1991](https://doi.org/10.1145/103162.103163)), retain that reading in binary64. A reading with zero contrast weight has no effect on contact.
- **Large systems.** If the exact solve exceeds the reporting budget, use the tested means for a complete crossing with no residual variation. For other over-budget fits, keep the binary64 verdict only when both scales agree and the contrast is clearly separated from both bounds. Use the same precision guard as ranking, plus the norm of the reading corrections times the sensitivity of the contrast. Withhold this target on contact or within that guard.

These `p`-values are numerical reporting conventions. In a split plot, use the standard error of the factor's own stratum. The rule adds no tolerance and does not decide whether the standard error is zero.

*Reference cases.* With a margin of ±0.1 and identical replicates, 7.0 to 7.1, 0 to 0.1 and 3.0 to 3.1 all give `p = 0.5`. So do blocks (1.1, 1.2) and (1.2, 1.3), grouped readings (7.1, −6.9) against zeros, and a ratio of 11 to 10 against bounds of 1/1.1 and 1.1. A change from 7.0 to 7.099999999999999 is `equivalent` and one to 7.100000000000001 is not. With a margin of ±2.5, 0 to 1 and 2⁵² to 2⁵² + 1 are both `equivalent`. Readings 1.0000000000000002 × 10¹⁷ and 1.0000000000000003 × 10¹⁷ are stored 16 apart, so a margin of 16 gives contact and a margin of 10 gives `p = 1`.

For a noisy interaction, take observations (100, 101) in each of three reference cells. The other level has pairs (91, 92), (111, 112) and (101, 102). The equally weighted change is 1, with a 90% upper endpoint of 1.7933000275834623.

With log readings (1, 1) and (1, 1.1), the upper endpoint is reported as 1.205394941163945. An upper bound of that value gives `not_shown_equivalent`.

## Response surfaces, predictions, and confirmation runs

A prediction requires finite binary64 estimates, interval endpoints and leverages. For both exact and floating-point fits on the log scale, each estimate and endpoint must be positive after exponentiation and rounding to binary64. Treat underflow to zero like overflow. Keep positive subnormals and raw-scale zeros. The fitted grid needs only the estimate and leaves it blank when unrepresentable.

### Interpreting predictions

Choose the scale before inspecting results. A raw fit estimates an arithmetic mean.
A log fit estimates a geometric mean after back-transformation. The bounds assume
equal error variance on the chosen scale. If spread grows with the mean, the
raw bounds can be too narrow at high responses.

Show the confidence interval for the mean beside the prediction interval for
one new unit when available. Both are pointwise at a prespecified setting.
Selecting a winner by searching the fitted response can reduce coverage, even
at tested settings. Checking a rounded candidate still uses the training data.
Keep search results separate from observations on independent confirmation runs.

At the center of the fitted numeric factors, a main-effects model can miss
curvature and bias the mean. An absent warning for curvature or lack of fit
does not establish adequacy. See the [paired calibration cases](effects-calibration.md#operating-characteristics-under-departures-from-the-model).

### Prediction and confirmation rules

- **Canonical analysis:** for fitted full quadratics with `≥ 2` numeric factors, eigenvalues of the symmetric second-order matrix `B` classify the stationary point solving `2 B x = −b` as `maximum`, `minimum`, `saddle`, or `ridge`. Rank deficiency uses relative tolerance `10⁻⁹` or the centered response tolerance, following [NIST/SEMATECH Appendix 5D](https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm) and Golub & Van Loan, 4th ed., section 5.4.1.
  - Form each cell slope by adding its treatment offsets before rounding, using the represented unit means and encoded rows. Let S be the larger of the largest absolute entry of B and the smallest cell maximum absolute slope. Treat the surface as a ridge if the weakest absolute eigenvalue is at most the larger of the response floor and 10⁻⁹ times the strongest, or if the strongest is at most 10⁻⁹ S. A single flatter cell can resolve shared curvature. For a stationary search start use only that cell’s slopes.
- **Supported region and prediction intervals:** for setting row `x` with leverage `h = x (XᵀX)⁻¹ xᵀ`, confidence intervals use `s √h`, two-sided prediction intervals for `m` new units use `s √(h + 1/m)`, and one-sided bounds use `s √(h + 1)`. Intervals follow Montgomery, Peck, and Vining, chapter 3. A setting is **supported** when inside fitted numeric ranges, present in fitted categorical combinations, and satisfying `h ≤ h_max (1 + 10⁻⁹)` (hidden extrapolation otherwise).
- **Prediction unit.** Each future unit must resemble the units that supplied the residual variation across all fitted blocks for that response. The `runs` field counts predicted independent units. A fit that includes averages does not establish the stated coverage for an individual run.
  - Named and candidate predictions report `runs_per_unit` as the minimum and maximum `value_count` across fitted units. Count only present values. The range `[1, 1]` means individual runs, `[2, 2]` means averages of two runs and `[1, 3]` means the fit mixes individual runs and averages. A group average is geometric on the log scale.
  - Each candidate limit uses its own response's prediction unit. When the search checks fitted limits and refuses a candidate, `response_runs_per_unit` follows the order of `response_labels`. For `prediction_interval_too_wide`, both lists include only the intervals that exceed their ranges. Equipment checks return `limit_runs_per_unit` keyed by limited response ID, including responses omitted from a filtered read.
  - Older captures retain the objective's fitted counts. If a limited response's counts and unit are absent, describe its interval in units without assuming how many runs contributed.
- **Optimum search:** for maximizing or minimizing full quadratics, SciPy SLSQP searches each fitted categorical combination within its numeric ranges and leverage bound. The method follows Kraft (1988), *A Software Package for Sequential Quadratic Programming*, DFVLR-FB 88-28. Starts include fitted design points, the box center and any supported stationary point off a ridge. Divide the linear and quadratic coefficients by the largest absolute coefficient, or one if all vanish. Among normalized objective values within `10⁻⁹ × max(1, |best|)` of the best, prefer smaller coded coordinates in factor order with tolerance `10⁻⁶`. Among points still tied on every coordinate, prefer the best objective, then the smallest coordinates in factor order.
- **Limit verdicts:** a single limit uses one-sided bounds for one new unit at the pinned confidence level. Ranges use the two-sided prediction interval. Strict containment passes. Bounds wholly outside the limits, including contact from outside, fail. Other cases are `unknown`. Block spread exceeding `s` emits `blocks_differ`.
- **Execution blocks.** Search each named fitted block separately, fixing its indicator row for the objective, leverage, prediction interval and every limited response. The single unblocked search and an unblocked prediction with no block selected return `block = null`. The unblocked prediction includes the interval for one new unit.
  - The fitted grid and the prediction form can show an equally weighted mean across blocks. Preserve the low part of each block weight. When the result is within the precision guard of zero, use the represented projection at the supplied setting within the exact arithmetic budget. For this average the form reports the estimate and mean confidence interval. The prediction interval, one-sided bounds and `runs` are null, even without a response limit. Any limit verdict is `unknown` with no bounds.
- **Block support.** Each response supplies its fitted ranges, categorical combinations and maximum leverage. Check the reported decimal setting against each range, even if distinct endpoints have the same numeric code. Only a setting observed in that block counts as tested there. An unsupported prediction gives an `unknown` candidate verdict even in an unblocked search. If the limited response lacks that block, the verdict is `unknown` and the prediction is absent.
- **Block verdicts.** Recheck support and the strict limit verdict in reporting units at every retained candidate. Constrained candidates must pass every limit in their block. The verdict applies only to that block. When named and unlabeled blocks coexist, the search skips the unlabeled block and reports `execution_block_required`. The read lists unsuccessful named searches in `candidate_refusal.blocks`, including when a label is also required or the search succeeded elsewhere.
- **Constrained search:** with `constrain_candidates`, intersect numeric ranges and categorical combinations across the objective and all limited responses. Apply separate smooth inequalities for each response's leverage and each finite endpoint on the analysis scale. Subtract the response origin from each limit before comparing it with the centered prediction. Scale each endpoint distance by the larger of the largest absolute numeric-term coefficient (using fitted cell slopes for quadratic models) and residual SD, or one if both vanish. Reserve the larger of `10⁻⁹` in normalized units and two floating-point steps at the bound. Recheck support and strict verdicts in reporting units, including at feasible starts and solver exits.
  - For each categorical combination, return a supported stationary maximum or minimum in the requested direction immediately when it passes every limit. Otherwise, with active limits, also start SLSQP halfway from the common box center to the center of each face. Vary one numeric coordinate at a time, adding at most two starts per axis.
  - With two observations at each of −1, 0 and 1 per group, use `5 − x² ± 2` in M and `1 − x² ± 2` in N. Fit a shared quadratic coefficient and separate intercepts and slopes. For an upper limit of 10.25, the negative root of the one-sided 95% prediction boundary from R's `predict.lm` is −0.62544785 in M. In N the stationary maximum at zero passes.
  - For `5 − x² ± 1` at each of −1, 0 and 1, R's `predict.lm(interval = "prediction", level = 0.9)` gives a one-sided 95% upper bound of 8.076145 at both ends and 9.076145 at the center. With an upper limit of 8.5, maximizing the mean gives two tied settings near ±0.58352317. The tie rule selects the negative setting. Adding 2⁴⁰ to the observations and limit moves it to −0.58383424 after reserving two floating-point steps. With an unshifted limit of 8.0761, both ends have verdict `unknown` but a setting near −0.99068709 passes.
  - Boundary flags include every constrained response. Return the original decimal at a fitted range endpoint.
- **Search outcomes:** an unsuccessful local search returns `no_feasible_setting` without proving infeasibility. With an intercept, prediction weights sum to one. Cauchy–Schwarz gives `h ≥ 1/n` for `n` independent units. A range narrower than `2 t s √(1 + 1/n)` on the analysis scale cannot contain a one-unit interval (`prediction_interval_too_wide`). The independent model uses the smaller of `1/√n` and the magnitude of the first inverse QR diagonal, rounds the width down and widens log bounds before comparison. Near equality the strict verdict governs.
- **Unrepresentable optimum.** If a supported optimum has an unrepresentable prediction, omit that candidate and report `candidate_refusal` with `prediction_out_of_bounds`. Keep the rest of the objective's fit and every other response. This reason means that the search found a setting, unlike `no_feasible_setting`.
  - Keep the candidates of other blocks and categorical combinations if their predictions are representable. `out_of_bounds_blocks` lists the named blocks with an unrepresentable optimum, and `blocks` lists only the searches without a feasible setting. If both occur, the reason is `prediction_out_of_bounds`. An unlabeled block still takes precedence with `execution_block_required`, and both lists remain.
  - `response_labels` lists the limited responses only if the search enforced their limits. A constrained setting cannot pass a limit if that response's prediction is unrepresentable there.
  - *Reference case.* Maximize a full quadratic in `x` on the log scale with two observations of 1, 10²⁸⁰ and 10²⁸⁰ at −1, 0 and 1. The optimum is `x = 0.5`, with leverage 0.359375 below the maximum of 0.5. Its log mean is `1.125 · 280 · ln(10)`, or 725.314, above the binary64 limit of 709.783. With 10²⁷⁴ instead, the mean is finite and the search reports the candidate. With 1.01 × 10²⁷⁴ it does not.
  - *Underflow case.* Minimize a full quadratic on the log scale with two readings each of 10⁻³⁰⁰, 10⁻³⁰⁰ and 10⁻¹⁰⁰ at −1, 0 and 1. At `x = −0.5` the fitted log mean is approximately `−325 ln(10)`. The estimate rounds to zero, so the minimum is unavailable. If another objective selects this setting, a lower limit of zero on the log response gives `unknown`.
- **Rounded settings:** **Check settings** copies the candidate's execution block and exact natural values into the prediction form. Editing clears results. Predict again to check the objective and every limited response at the entered equipment values and block.
  - A search refusal identifies all limited responses for manual checks, including those that did not cause the refusal. Each input digest must match the displayed fit. Decimal values outside a fitted range remain unsupported even when their codes round to an endpoint. The form distinguishes unsupported predictions from passing limits, as in the [R reference](../../backend/scripts/effects_reference/README.md#constrained-boxbehnken-reference).
- **Confirmation runs.** Effects excludes `validation` runs from the fit and groups them by declared block and planned factor values (within `10⁻⁹` coded units). Runs at the same setting in different blocks have separate comparisons. Members of a replicate group must share a block, whole-plot label and exact planned levels, and the group cannot reuse the name of a fitted group. Otherwise Effects withholds every affected comparison (`replicate_group_inconsistent`).
  - Every run's declaration stays in the replication checks and input digest. Its result enters the digest only when the response reports it in a comparison. This excludes a run missing a planned level, and every run when the outcome is withheld, a refusal, a screening fit or a split plot.
  - A displayed output unit, including a candidate limit's, comes from a current value on a run in the design's fitted units. A validation run or another excluded run never supplies it. Without such a value the read shows no unit.
  - Within a block and set of factor units, sort planned settings in factor order by numeric value or category label. Add each run to the first group where its setting is within tolerance of every member, starting a new group if necessary. Use the first setting for the prediction. Flag the group as outside the range if any member exceeds a fitted physical range, even when its code rounds onto an endpoint.
  - Only current numeric results, including zero, count toward the observed mean. The API reports the contributing run count in `m` and the independent unit count in `units`. Effects compares the observed mean with the prediction interval for that many independent units.
  - On the log scale, a single positive observation or identical positive readings keep their recorded value. A zero or negative reading leaves the mean and comparison unavailable. When a forecast is available, the group keeps its interval and reports `non_positive_response`. Per-run limit checks still use the observed values.
  - The [censoring gate](#experimental-units-and-inputs) applies to each current result. A result that censoring can change is unresolved, even without any numeric reading. Its run stays in the evidence with no value and an `unknown` limit verdict. Its group keeps the point prediction and the other runs' inclusive limit verdicts, but has no mean, interval or comparison (`censored_result`). `m` leaves out the unresolved run and `units` leaves out its whole unit. For example, a peak known only as above 12 beside an independent peak of 4 gives `m = 1`, `units = 1` and no mean.
  - Counts and extreme censoring limits describe selected readings. They do not establish the time or identity of the final observation required by `last:v1`. Keep the verdict unknown even for a single such reading. Show withheld fits alongside counts of pass, fail and unknown per-run limit checks across the loaded responses, including responses hidden by the display filter.
  - An unrepresentable forecast gives `prediction_out_of_bounds`. Keep any available observed mean and per-run limit checks. If only an interval endpoint is unrepresentable, keep the point prediction and omit the interval and comparison.
  - If no run contributes in an otherwise valid group, Effects reports the block's point prediction and `no_current_values` without an interval or verdict.
  - When both the interval and the mean are available, `observed_runs_per_unit` reports the minimum and maximum number of contributing runs among nonempty confirmation units. A pair and a single run give `[1, 2]`. Show a warning beside the verdict when the fitted and observed unit sizes differ or either varies, even if the two ranges match. These counts leave the interval and verdict unchanged.
  - In captures without the observed range, a single unit contains all `m` contributors. When `m` equals `units`, each unit has one value. Otherwise leave the range unknown. The `grouped_units` flag alone cannot distinguish fitted groups from observed groups.
  - [Saved confirmation history](analysis-plan.md#bind-and-check-one-run) compares one observation with the original one-unit interval and separately with the inclusive response limits declared at commitment. Live groups use the current plan. Omit comparison warnings when the check is unavailable.
- **Unresolved confirmation blocks.** A confirmation must match the exact fitted block label, even for a single named block. Unlabeled confirmations can use only a fit with no block labels. For a missing or unseen block, keep the observed results, inclusive limit verdicts, unit count and available mean. Withhold the predicted value, interval and comparison (`execution_block_not_fitted`). Replicate, censoring and missing-value reasons take precedence over prediction failures, in that order.

### Independent check of prediction covariance

For a fixed independent-unit design `X`, let `G = XᵀX` and let `U = R⁻¹` be the stored inverse triangular factor from QR. The check compares the unscaled covariance `UUᵀ` with `G⁻¹` even at zero residual SD. It clears power-of-two denominators of the binary64 entries and computes `ε = ‖UᵀGU − I‖∞` (maximum absolute row sum) exactly with integers.

By Gershgorin’s theorem, the eigenvalues of `UᵀGU` lie in `[1 − ε, 1 + ε]`. The two Gram matrices of `G¹ᐟ²U` have the same eigenvalues, so `‖G¹ᐟ²(UUᵀ − G⁻¹)G¹ᐟ²‖₂ ≤ ε`. For any rows `u, v`, the absolute covariance error is therefore at most `ε √(h(u) h(v))`, where `h(u) = u G⁻¹ uᵀ`. With `u = v` this bounds relative leverage error for every nonzero row, including untested settings. See Horn and Johnson, [*Matrix Analysis*, 2nd ed., sections 1.3 and 6.1](https://doi.org/10.1017/CBO9781139020411).

Return the bound only for finite matrices, positive residual degrees of freedom, full numerical rank and `ε ≤ 10⁻⁸`. Limit `X` to 32 columns and 200,000 entries. Its column count times the largest integer bit length after clearing denominators must be at most 4,096. Zero means exact agreement. An unavailable bound withholds agreement.

The check excludes input identity, factor coding, coefficients, residual variance, stored training leverages, rounding in query evaluation and decisions about support or limits.

### Conditioning of quadratic support and search

The normalized rank test admits designs whose leverage errors can exceed the support tolerance. For independent quadratics use the [term calculation](#response-origin-and-numerical-precision) work limit for the full system. For this single inverse also admit up to 64 columns and 32,768 distinct-row entries when the sum of column bit lengths after clearing denominators separately is at most 4,096. This counts short indicator columns at their own width. Exceeding both budgets gives `prepared_payload_too_large`.

Reuse the integer Gram adjugate and determinant with column scales restored. Compute the largest training leverage M over distinct rows with replication included in the Gram matrix. Compare `10⁹ h ≤ (10⁹ + 1) M` exactly before rounding either number for display. This covers named points, grid points, equipment probes and candidate feasibility on the encoded rows. It does not certify the physical coding, fitted means or interval endpoints.

For continuous search and equipment checks require the covariance check above for the objective and each enforced limit. Write A = ‖|X| |U|‖F, with entrywise absolute values. Require

    ε + 8 (p + 4) 2⁻⁵² max(1, A) ≤ 10⁻¹⁰.

For the minimum-norm weights w with x = wX, ‖w‖₂ = √h. Hence ‖|x| |U|‖₂ ≤ √h A. The dot product bound γₚ = pu/(1 − pu), u = 2⁻⁵³, bounds projection error by γₚ A √h. Squaring and summing adds at most γₚ times the squared computed norm.

The allowance above covers these terms and their products for p ≤ 32 under the arithmetic assumptions below (Higham, [*Accuracy and Stability of Numerical Algorithms*, chapter 3](https://doi.org/10.1137/1.9780898718027)). This reserves a tenth of the tolerance for binary64 evaluation. It cannot decide points arbitrarily close to the cutoff.

Outside this envelope skip continuous search (no candidates, `no_feasible_setting` for an active constrained search) and report `covariance_unresolved` for equipment. Inside it, SLSQP still uses smooth binary64 slacks and makes no global optimality guarantee. Accept an equipment box only if its upper leverage enclosure also fits the support limit reduced by a relative 10⁻¹⁰. This covers the covariance discrepancy because stored-factor leverage is at least (1 − ε) h. Point checks remain available even for nearly linked factors.

### Physical equipment settings

The live Effects read provides an `equipment` entry for each selected maximizing
or minimizing response with an independent numeric fit and compatible current
fits for every active response limit. A filtered read loads those fits even when
it omits their response rows. The equipment input digest binds the experiment,
objective response ID, participating specification versions and fit inputs, and
the active limits. It is independent of confirmation results, whether a candidate
search succeeded and whether the plan constrained that search.

A workspace viewer can send this digest, response ID and optional execution
block to `POST /api/experiments/{experiment_id}/effects/equipment`. The private
read loads one current scientific snapshot, releases the transaction and fits
the participating responses on the server. It saves no settings or results.
The request body is limited to 16 KiB and supplies exactly one of these maps,
keyed by every active factor ID in planned units.

- `setting` gives a decimal `value` and a nonnegative `half_width` per factor.
  The value keeps the full precision of a fitted midpoint or a candidate copied
  with **Check settings**. It accepts up to 383 characters including an optional
  sign and exponent. After expansion it allows at most 38 integer digits and
  343 fractional places, covering a 19-place half-range times a binary64 code.
- `axes` gives decimal `low`, `high`, `step` and optional `half_width` (zero by
  default). This search requires a full quadratic objective.

Half-widths and grid coordinates allow up to 38 digits and 18 fractional places.

The equipment read fits the selected response and active limits without running
the continuous candidate search. An unavailable fit or unsupported objective
returns `effects_equipment_unavailable` with a prompt to reload Effects.
A changed digest returns `effects_equipment_stale` and requires a fresh Effects
read. Invalid coordinates and missing or unknown execution blocks on the objective
return `invalid_equipment_input`. Grid increment errors name the factor and the
rule for its physical span. Hidden experiments and responses return the
generic `not_found` refusal.

Check the prediction covariance of the objective and every limited fit once
before evaluating settings. If any check is inconclusive, withhold passing
settings and report `covariance_unresolved` for the point.

For numeric factors, check the supplied decimal setting in planned units and the
closed box formed by adding and subtracting each nonnegative half-width. Use one
fitted execution block across the objective and every active limited response.
A blocked objective requires an explicit fitted block. Each response uses its
own indicator row for that block. A limited response missing the block leaves
the check unresolved.

Use the physical ranges of the contributing runs for each response. A decimal
outside a range stays outside even when its code rounds to the endpoint.

At each checked point, replay the reported estimate, leverage and one-unit bounds
from the fitted row. Require support and a strict pass in reporting units on every
limit, including any on the objective. A range uses both two-sided endpoints.
A single limit uses the corresponding one-sided endpoint. An unknown limit verdict
fails this requirement.

A violation identifies a physical point, its code and the failed check. An
unrepresentable prediction or disagreement on replay leaves the point unresolved.
An unrepresentable bound on the box leaves the tolerance check unresolved.

Enclose the model row over each box using monotone coding, endpoint products and
the interior minimum of a square. Bound the centered base and QR correction
separately before adding them. Bound the [numerical zero threshold](#response-origin-and-numerical-precision)
using the absolute row, taking zero as the minimum magnitude of any column
that crosses zero. Where the threshold comparison is uncertain, include both
zero and every possible nonzero mean.

Sum squared projection bounds through the inverse QR factor to bound leverage.
Widen the centered interval for one new unit, then restore the response origin
to each endpoint before back-transformation. For the interval arithmetic and
dot product error bounds see Moore, Kearfott and Cloud,
[*Introduction to Interval Analysis*](https://doi.org/10.1137/1.9780898717716),
chapters 2 and 5, and Higham,
[*Accuracy and Stability of Numerical Algorithms*](https://doi.org/10.1137/1.9780898718027),
chapter 3. Allow 4(p + 4) times binary64 epsilon times the absolute product sum
plus an underflow allowance for p columns, covering both reductions. Assume
gradual underflow and platform math functions accurate to one unit in the last place.

With zero residual variance, use rational interval arithmetic on the exact represented
coefficients. Round each end once. Keep the binary64 enclosure if the system is too
large to solve. In both cases extend the bounds to the reported mean of every tested
setting inside the row bounds, because it can differ from the fitted mean.

A box passes only when the bounds cover every point or a passing probe represents
the single coded setting of an in-range box. Bisect in physical units along the axis retaining the
largest fraction of its original span. Break ties by coded width and keep both
halves. A failing probe must replay inside the physical box. An inconclusive
bound after 128 splits returns budget exhaustion.

These checks use the stored coefficients, inverse QR factor, residual SD and
critical values. The covariance check can withhold a result. The leverage reserve applies to
support only. Interval widths continue to use the stored factor.
Intervals are pointwise and provide no simultaneous or post-selection coverage
guarantee.

### Equipment increments

For a maximizing or minimizing full quadratic, enumerate the physical grid in
design order with the last factor changing fastest. An axis starts at its low
value. Its positive decimal step must divide the span exactly. Equal endpoints
request one setting. Count the grid with rational arithmetic, then generate each
setting directly from its integer indices in decimal.

Rank passing centers by their reported estimate. Keep the first setting in grid
order on an exact tie. Report the best center and its tolerance check separately
from the best center whose entire tolerance box passes. Both objectives refer to
the estimate at the center. Every active limit still applies throughout the box.

The read returns the total count as decimal text. When no checked center passes,
`rejected_example` gives the first failed or unresolved setting. It explains
only that setting.

In the Box–Behnken reference F, minimizing over the three
tested levels on each axis gives 19 supported centers out of 27. The lowest
estimate is 2.940875 at (0.65, −1.45, 3.75). With ±0.1 on every axis the first
factor can reach 0.55, outside the fitted range. The best setting passing the
full tolerance is (1.95, 0.35, 3.75).

Check up to 4,096 centers. An incomplete scan or an unresolved point leaves the
best observed settings provisional and withholds the overall bound. Check up to
32 boxes in score order, stopping at the first pass. After the first box, share
another 128 splits across the remaining boxes. Give each half the remaining
budget rounded up and the last box the remainder.

For a complete point scan, the best center score still possible after excluding
boxes with a violating point bounds the best setting that tolerates the full
variation. This is an upper bound when maximizing and a lower bound when
minimizing. An unresolved or unchecked box ranked ahead of the choice,
including an earlier tie, prevents declaring the choice optimal. Only a complete exclusion supports infeasibility.

## Printed numbers

Print declared limits and margins in full. Start with four
significant figures for measurements and four decimal places for probabilities. Increase precision
when rounding would put a value on the wrong side of a limit, margin, interval, detection threshold
or test level. Keep equality and strict order distinct. When needed, use the shortest decimal that
reads back as the stored value.

Keep an estimate, its nested intervals and one-sided bounds in order. Apply the same rule to a
saved observation, a group mean and its runs, and the detection threshold and detectable effect
beside a contrast. On the log scale preserve each ratio's position relative to 1.

A test on the analysis scale can disagree with a comparison of separately rounded ratios.
When no available precision resolves the discrepancy, mark the decision as made before
rounding. If a p-value and the equivalence verdict disagree, explain
which interval condition determined the verdict.

Display a supported point on the fitted curve even if neither neighbor is supported. Leave
a gap wherever the fit withholds an estimate.

Compare summary statistics and plotted points with the declared range as decimals. When a
threshold filters the results matrix, each visible value must remain on its side of that threshold.
A group can contain nearby settings. If any member exceeds the fitted range, identify the displayed
setting as representative and the warning as applying to the group. Saved response tables follow
the same filter rule as the live matrix.

Place horizontal guides at the original numeric coordinates of the limits and screening margins.
Print both screening margins beside the effects they judge. A reported block difference prints
above the residual SD, and above 1 as a ratio and as a multiple of that SD. If the stored ratio is
exactly 1, state that it rounds to 1.

A factor outside the fitted model still follows the model's level order. Sort finite decimal labels
by value, breaking ties by label. Interpret Unicode decimal digits, underscores and exponent
bounds as the model does. Use Unicode code point order for every label if any label is nonnumeric.

Print a stationary coordinate in coded and in natural units on the same side of the range as its
stored values. Print the stored decimal when converting it to binary64 would change that side.
If the fit accepts a coordinate beyond a planned endpoint, print both stored values in full and label the point **Within tolerance**.

Print summary statistics, runs and plotted points on their side of a declared target. Print ranked
runs so that their values, or their distances from the target, keep the order and ties of the ranks.

When residual error is zero, an estimate can count as on a TOST margin although its stored value is
just inside or outside. Print that stored value in full and state that it is on the margin at recorded
precision. An interval of no width with p = 0.5 identifies this contact.

Print both ends of a TOST interval on their stored side of the margin. For a point interval with
p = 0.5, report contact at recorded precision. For a wider interval, a ratio verdict also requires
the logarithms to be inside. When both printed ends are inside but that verdict is negative,
state that the TOST interval is not strictly inside before rounding. Do not name an end. Keep the notes on the margin of error and the simultaneous margin of
error separate, in the table and on the plot.

## Refusals and scope exclusions

Model refusal precedence: `analysis_plan_missing`, `replicate_group_inconsistent`, `factor_units_differ`, `no_factors`, `undeclared_replicates`, `model_factor_unavailable`, `split_plot_requires_all_factors`, `interaction_not_estimable`, `non_finite_response`, `non_positive_response`, `single_level_factor`, `empty_cell`, `no_residual_degrees_of_freedom`, `rank_deficient`, `omitted_factor_confounded`, `comparison_family_too_large`.

Named predictions use the same fitted inputs and input digest as the corresponding Effects response. The prepared byte limit applies to the data prepared for that request. The prediction omits the display grid and skips the candidate search when its result cannot affect the input digest.

An unrepresentable named prediction returns `prediction_out_of_bounds`. If a limited response has such a prediction at a candidate, keep the candidate. Report the limit as `unknown` with this reason and without a prediction or bounds. An unsupported prediction stays in the read if it is representable.

*Reference case.* Minimize `(x − 500)²` with observations at 0, 0, 1, 400, 400 and 1000. A limited log response has the values 1, 1, 18 and 1 at 0, 0, 1 and 1000. Its fitted log mean is `x (1000 − x) ln(18) / 999`, or 723.316 at the candidate `x = 500`. This exceeds the largest finite binary64 logarithm, 709.783.

Excluded from this specification: unbalanced split plots via REML, more than two strata, random-block prediction, multi-response joint optimization, automated model selection or outlier removal, covariates, three-factor interactions, and multiplicity adjustment across factors or responses.
