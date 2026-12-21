# Prediction coverage after selection

These synthetic development cases check
[Effects predictions and confirmations](study-effects.md#response-surfaces-predictions-and-confirmation-runs)
in memory. The published seeds and outcomes support regression testing only.

```sh
make test-unit TEST_PATHS=tests/test_effects_calibration.py
```

## Design and draws

Use three numeric factors A, B and C. The Box–Behnken design has the twelve
edge midpoints of the cube [−1, 1]³ in lexicographic order, then three centers.
Each row is independent. Fit an intercept, three main effects, three pairwise
products and three squares on the raw scale. Five residual degrees of freedom
remain.

Draw independent standard normals Z and W in that order. The paired errors
are Z and 0.6 Z + 0.8 W.

## Fixed setting and finite selection

Both true means are zero. Spawn training and confirmation streams in that order
from NumPy `SeedSequence(20261219)`. Use `default_rng` with shape (4096, 15)
per training draw and (4096,) per confirmation draw. Compare row one with the
first row maximizing the fitted primary response. Both choices use the same
fresh error pair in each trial.

For fitted value F, new observation Y, residual SD s and leverage h, use the
[prediction statistic](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd512.htm)
T = (F − Y) / (s √(1 + h)). Check T ≤ t₅(0.95) for the primary lower bound and
|T| ≤ t₅(0.975) for the two-sided interval. Joint coverage requires both the
primary lower and secondary upper bounds to cover. Reverse the secondary sign.
The [Bonferroni comparison](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)
uses t₅(1 − 0.05/26) for two responses at 13 distinct settings. It applies only
to this finite menu. R 4.4.2 gives the count references from the same draws
using `lm.fit`, the diagonal of X(XᵀX)⁻¹Xᵀ and `qt`.

To repeat the R check, export the NumPy draws with `numpy.savetxt` at its
default precision. Write one row per trial with 15 training values followed
by the fresh value. Stack the primary rows above the secondary rows.

Read the file with `d <- as.matrix(read.table(file))`. For the 15-row design
matrix X, use `fit <- lm.fit(X, t(d[, 1:15]))` and column residual norms
divided by √5. Get the selected rows with
`max.col(t(fit$fitted.values[, 1:4096]), "first")` and apply those rows to
both responses. The future values in `d[, 16]` enter only the coverage check.

## Continuous choice and confirmation

For start i use spawn keys (i, 0) for training and (i, 1) for confirmation
with the same seed. The means are zero and 0.6 A + 0.2 B². Maximize the primary
response. Require support for both responses, a primary lower prediction bound
strictly above −1.5 and a secondary upper bound strictly below 2. Compare
enforcing the limits during search with checking them after selection.

At start zero, an independent R calculation gives a local solution near
(0.712682956, −0.500086953, −0.781449083). With both bounds active, solve for
zero slack and zero gradient of the fitted objective plus the two weighted
slacks. Newton iteration from (0.7, −0.5, −0.8, 1, 1) gives positive weights
1.461541 and 1.441228. Compare coordinates within 10⁻⁶ to allow for search
tolerance and the strict bounds. Check both named predictions and candidate
bounds by exact rational projection of the training data and R quantiles.

Save the setting and both predictions before drawing one validation pair.
Adding 8 ABC to the secondary mean leaves every training row unchanged.
It can change the confirmation at an untested setting. The Effects read must
exclude the validation unit from training and reproduce the original interval.

False acceptance counts accepted choices with a fresh primary below −1.5 or
secondary above 2. Divide by all starts for the overall rate and by accepted
choices for conditional failure. Count coverage and observed compliance over
all selected settings, including rejected choices.

A withheld fit and an unresolved search each count as a start without a
selection. An unsuccessful local search leaves feasibility open. An empty
denominator gives no estimate or
[Wilson interval](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm).
The four starts exercise the denominators and carry no target rate.
