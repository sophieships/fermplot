# Prediction coverage after selection

These synthetic development cases check
[Effects predictions and confirmations](study-effects.md#response-surfaces-predictions-and-confirmation-runs)
in memory and through the [experiment API](#from-run-count-to-a-saved-prediction).
The published seeds and outcomes support regression testing only.

```sh
make test-unit TEST_PATHS=tests/test_effects_calibration.py
```

## Calibration records

`study_model_version` identifies the independent-unit model used for the fit.
The [pilot](../../backend/scripts/study_calibration/__main__.py) and
[response-surface](../../backend/scripts/study_calibration/surfaces.py)
programs require a matching checkpoint header, including this version, to resume.
The [paired simulation](../../backend/scripts/study_calibration/closed_loop.py)
reports the version and starts a fresh run each time.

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

## From run count to a saved prediction

The [API regression](../../backend/tests/test_design_closed_loop_api.py)
uses the guarded test database. It installs synthetic measurements through
fixtures and uses the application to publish responses. Three cases share
one training draw and one independent confirmation draw. They check a
decision and its scoring. They do not estimate a frequency of success.

```sh
make test-integration TEST_PATHS=tests/test_design_closed_loop_api.py
```

Ask for 80% [detection power](design-sizing.md) for a change of 2.25 in
the endpoint average minus midpoint contrast for A. Assume independent
errors with SD 1 and allow one missing result. Reserve one of 16 slots
for confirmation. Match the 15-run Box–Behnken sheet to the
[preview](design-planner.md) in execution order before adopting it.

Use the same edge order as above. In R, build X with
`model.matrix(~(A+B+C)^2+I(A^2)+I(B^2)+I(C^2), d)`. Let v be the diagonal
entry for `I(A^2)` in `chol2inv(qr.R(qr(X)))`. For the intact sheet and
each deletion use `df = nrow(X) - 10` and the noncentral F probability
`pf(qf(.95,1,df),1,df,ncp=2.25^2/v,lower.tail=FALSE)`.
Power is 0.927393 intact, 0.825505 after losing an edge result and
0.847413 after losing a center result.

Lose the first edge measurement. The original run still consumes a slot.
With the confirmation reserved, the planner refuses a replacement at 16
slots and offers the original edge at 17. Preview that option only.

Use training Z for start 1. Center a quadratic at (0.5, −0.5, 0.5) with
mean 30 minus three times squared distance. Fit the other 14 observations.
Enumerate the 27 settings with coordinates −0.5, 0 and 0.5.
Maximize the fitted mean among supported settings whose one-sided 95%
lower prediction bound exceeds 27.

An independent R fit with `lm.fit` and four residual degrees of freedom
selects (0.5, −0.5, 0.5). Its estimate is 29.918060 and lower bound is
27.637483. Save the forecast and two-sided 95% interval [26.947913, 32.888207]
before changing to a main-effects model and revealing confirmation Z.

Only two settings meet the support and lower bound requirements. Adding
an ABC term changes none of the training means. The later main-effects
interval contains all three possible observations.

- The quadratic yields 30.061910 at the true best setting in the menu.
- Adding 22 ABC yields 27.311910. This falls below the one-sided lower
  bound but inside the original two-sided interval and above the minimum.
- Adding 48 ABC yields 24.061910, below the minimum and outside the
  original interval. The best mean in the menu exceeds the selected mean by 9.

## Paired development simulation

Run the [in-memory calculation](../../backend/scripts/study_calibration/closed_loop.py)
from the same 15-run sheet, with the same missing edge, minimum and grid.
These unblinded results describe this layout and loss only. The simulation
does not repeat sizing, adoption or the later model change.

```sh
make test-unit TEST_PATHS=tests/test_closed_loop_calibration.py
cd backend && uv run --no-sync python -m scripts.study_calibration.closed_loop
```

Use starts 0 through 255 with the training and confirmation streams above.
Keep all 15 positions in the training draw and mark the first value missing.
Fit once per start and use the [equipment grid](study-effects.md#equipment-increments).
Save the selected setting and forecast before drawing confirmation Z.
Use that same error for ABC coefficients 0, 22 and 48. Each surface has its
own tally over the paired starts.

The API and in-memory checks agree on the shared forecast and three outcomes
at start 1. At start 3, the largest supported lower bound is 26.933470
at (0.5, −0.5, 0.5). Neither grid search finds a qualifying point. The
simulation skips confirmation in that case. A scientist can still request
a separate prediction at a named setting.

The search covers only the 27
checked points. All have leverage at most 0.53125 against a training
maximum of 1, so this example does not exercise rejection for lack of
support. An unresolved grid stops the simulation.

At start 27, just one setting qualifies. Its lower bound is 27.093128.
With 22 ABC the observed value of 26.468657 is inside the original
two-sided interval [26.279912, 33.285352] and below the required minimum
of 27. Both paths must report coverage and a failed confirmation together.

Each start costs 15 slots plus one for an accepted setting. Count an
observation below 27 as a failure. Divide failures by all starts and
separately by acceptances. Among acceptances check coverage of the original
one-sided lower bound and two-sided interval, including their endpoints.
Regret is the best true mean across all 27 points minus the selected true mean.

Record the commit, working tree state, independent-unit model version and
numerical library versions. Report each rate with its count, denominator
and 95% Wilson interval.
For n acceptances report mean regret and its Monte Carlo standard error,
the sample SD of regret divided by √n
([Morris, White and Crowther, 2019](https://doi.org/10.1002/sim.8086)).
Withhold estimates at zero denominator and the standard error for n below two.

For a short reference, repeat the R fit for starts 1, 3, 4 and 38. Start 38
selects (0, −0.5, 0.5), so all three observations equal 30.689987.
With 22 ABC, one confirmation fails in four starts and three acceptances.
The lower bound covers once and the two-sided interval twice. Mean regret
is 1.833333 with standard error 0.666667. The four starts cost 63 slots.
