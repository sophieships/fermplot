# Initial designs, follow-ups and repairs

A workspace viewer can compare run sheets with
`POST /api/experiments/{experiment_id}/design-proposals/preview`.
The read checks one snapshot and releases it before searching.
The search uses the shared interactive preparation allowance.
It saves no planned units, [analysis plan](analysis-plan.md) or results.
The response includes the experiment ETag. The digest covers that ETag,
the reviewer and workspace, the validated request with defaults, the prior
design and response evidence, changes to model membership and numeric
coding, and every proposal in execution order.

## Inputs

For an initial design use a planned experiment with no active planned units
or home runs. For a follow-up use a planned or active experiment with at
least one eligible planned treatment or control. The server reads the prior
design from the experiment. Request settings describe the new runs.

Count each active planned unit once, including a unit bound to a run.
Count each home run without an active unit once, even if archived. Retired
units and reference runs consume no capacity. The response reports this
total as `existing_count`.

Only independent treatments and controls enter
the design. Exclude validation units, blanks, archived executions and runs
without an active unit. An active split-plot declaration, a whole-plot
label or grouped or undeclared replication on a model unit prevents this
independent-run comparison.

The request must name every active factor exactly once. Supply numeric axes
in `factors`. The [mixed design catalog](#mixed-design-catalog) also accepts
one active categorical factor in `categorical` for an initial design.

For an initial numeric or mixed design, select an active `response_id` to use
its declared scale and output unit. No prior results are needed. Omit
`analysis_scale` when selecting a response. Otherwise, supply `analysis_scale`
(`raw` or `log`) or leave it unspecified.

The preview reports the scale in `response_scale`, or null when unspecified.
Use that scale for the noise
and the coefficient or contrast size. The log scale uses natural logarithms.
Changing the response or assumed scale requires a fresh preview.

The preview warns when the current analysis plan explicitly codes a numeric
axis as categories. Scores assume numeric coding for those axes. Using that
coding in Effects requires a new plan revision for those factors. With
unspecified coding, Effects can treat a multilevel numeric factor as categories.

A hidden experiment or unknown, retired or foreign factor or response returns `404 not_found`.
The request body limit is 16 KiB.

Each numeric axis supplies a decimal `low`, a greater `high` and an optional positive
`step` that divides the span exactly. Steps start at the low endpoint.
Planned factor values must fit the storage limits of 38 digits and 18 fractional
places. The planner subtracts the midpoint and divides by the half-range
exactly, then rounds once to binary64 as [Effects](study-effects.md) does.
The requested endpoints always code as −1 and +1.
A narrower proposed range triggers a warning because [Effects](study-effects.md)
can code it differently.

The proposed `count` includes `centers` and cannot exceed 128.
The confirmation `reserve` consumes capacity without allocating runs.
Require `existing_count + count + reserve ≤ capacity ≤ 500` and a storable
joint midpoint on the grid for any centers. Initial designs need at least
two non-center runs. A follow-up can add a single observation or only centers.

Only reserved centers carry the center role. Repeats, foldovers and repairs
of non-center units keep their non-center role even at the joint midpoint.

Withhold scores if any factor lacks two distinct planned non-center values
across the original design and additions. Each original model unit must have
complete planned settings within the requested ranges and use the current
units of measure. Recorded settings never fill gaps.

## Numeric designs

The model includes an intercept and quantitative main effects in request order
(X1, X2, …). The default is `main_effects`.
For `two_factor_interactions`, supply two distinct `interaction_factor_ids`
for one product or omit them for every pair.
The `full_quadratic` model adds every product and square to the main effects.
Allow up to 11 factors for main effects or one product, six for whole families.

The `term` array identifies the target coefficient. Use one factor ID for
a main effect, two for a modeled product, or one repeated twice for a square.
The positive `effect` is the coded coefficient magnitude on the analysis scale.

For a main effect use half the absolute endpoint difference at other factors’
midpoints. For a product use a quarter of the absolute difference of differences.
For a square hold the other factors at their midpoints and use the absolute gap
between the midpoint response and the average endpoint response. The positive
`noise` is the assumed residual standard deviation σ on the same scale.

### Prior information and missing values

For a follow-up, omit `analysis_scale`. Without `response_id`, every eligible
planned unit counts as fixed information, including units awaiting execution.
Supply an active `response_id` to count only runs with a current numeric value
for that response. `contributing_count` gives the number of fixed rows.

Use `response_scale` for both the assumed noise and coefficient size.
Zero counts on the raw scale. A log response
requires positive results and assumptions on the natural-log scale.

A stale, uncomputed or unavailable result on an eligible run requires a refresh.
Resolve ambiguous or incompatible outcomes first. Apply the [Effects censoring
rule](study-effects.md#experimental-units-and-inputs) before treating an
observation as numeric or missing. For example, a left-censored limit below
an observed maximum cannot change that maximum. Other responses and excluded
runs do not block a comparison.

- `pending_unit_ids` lists eligible slots without a bound run.
- `missing_unit_ids` lists eligible units bound to a run with a current missing
  outcome for the selected response, in planned order. Losing a replicate
  counts even when another run at that setting has a value.
  [Run status](../adr/0006-run-lifecycle.md) does not establish when
  fermentation ended.
- `missing_settings` lists distinct exact settings among those losses that
  have no contributing replicate in any block.

Each sheet assumes every proposed run yields a value. Withhold scores when
an existing model block would still lack a result or a pending setting would
still have no value anywhere. Bound units with missing results can remain
unmeasured at individual settings. The comparison checks statistical rank
separately.

### Blocks and prediction

Use `block_label` to assign all additions to one execution block. Omission
or null selects the unlabeled group. Allow at most twelve blocks including
the additions. Append an indicator for each other block in lexical order.
This fixed additive model assumes a common shift across settings as in
[Effects](study-effects.md#linear-model-coding-and-model-selection).
`shared_settings` counts distinct settings shared directly with contributors.

`baseline` scores the fixed rows alone and is null without contributions.
Predict in `prediction_block`, the requested execution block. For an unseen
block the baseline uses the lexically first contributing block as reference
and omits prediction errors. The unlabeled group sorts first, and `Week 10`
sorts before `Week 2`. The baseline has no proposed losses.

When every original block contributes, `alternative_phase` scores the same
additions in a separate block if the request joins an existing block, or in
the lexically first contributing block if the request starts a new one.
Predict in that alternative block for this comparison. `alternative_label`
describes the change.

### Sheets and order

Match the requested count and center allocation to two-level factorials,
Plackett–Burman screens, face-centered central composites and three-factor
Box–Behnken designs. See the [NIST design catalog](https://www.itl.nist.gov/div898/handbook/pri/section3/pri33.htm).
Definitive screens use a conference matrix, its negative and centers
following [Xiao, Lin and Bai (2012)](https://doi.org/10.1080/00224065.2012.11917877).
Omit layouts requiring unavailable midpoints and singular Plackett–Burman
sheets for a quadratic model.

Offer `surface_points` for a follow-up of two axial points per factor on
two or more axes. Any eligible planned unit makes this a follow-up, even
when all units are centers or none has a result for the selected response.
Only distinct original non-center settings supply `repeats` and `foldover`.
For a [mirror foldover](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3381.htm),
subtract each original coordinate from the sum of its requested endpoints.
Both sheets use complete copies of the eligible set and a distinct subset
for any remainder. A previous treatment at the new midpoint stays a treatment.

The `repair` sheet replaces each missing observation at its exact original
setting and preserves its center or non-center role. Count duplicate losses
separately. Require exactly `count - centers` missing non-center units, even
when a treatment is at the joint midpoint. Each missing center must match
the requested joint midpoint and use one reserved center. Add any remaining
reserved centers. Pending slots remain separate.

If the midpoint or counts prevent repair, omit the sheet and explain why.

Retain historical points between new steps in
the original design at their exact values. They cannot supply repeats or
foldovers. Omit the repair sheet if any replacement falls off the grid.

The planner searches corners with replication. For quadratics cross the endpoints
with each available midpoint or the nearest interior pair on odd grids.
Exclude the joint center from the search. On one axis use the nearest
noncentral interior pair or the quarter points without a step.
Discard interior values outside storage precision.

Let M = XᵀX, c select the target, v = cᵀM⁻¹c and A sum the diagonal
of M⁻¹ over factor terms only. Include the prior contributions and
reserved centers in M. Leave block variances out of A so the reference choice
cannot affect it.

The targeted search minimizes v^0.85 × A^0.15. These weights are planner
choices following the compound criterion approach of
[Cook and Wong (1994)](https://doi.org/10.1080/01621459.1994.10476794).
D maximizes log det M. I minimizes the average of xᵀM⁻¹x across the prediction
grid. See Atkinson, Donev and Tobias, *Optimum Experimental Designs, with SAS*,
chapter 12.

Enumerate up to 1,024 multisets when their count times the run count and
squared model width is at most 8,000,000. Otherwise use bounded single-row
exchanges from multiple starts with pivoted QR to supply independent rows.
Also start each targeted, D and I search from every matching standard sheet
whose non-center settings all belong to the search grid.

For k exchangeable runs, allow k to 4k steps per start. If the budget would
allow only b < k steps comparing all k removals, compare b removals at
each of k steps instead. Cycle through consecutive run positions and
compare each with every grid point. Accept at most one improving exchange
per step. Stop early when every position has been checked without an
improvement since the last exchange.

Use a fixed search seed and share finalists across criteria. Prefer finalists
meeting the non-center rule.

For the target, prefer finalists retaining rank after every single loss.
Within 1% of the best targeted criterion among those eligible, minimize the
worst remaining target variance. For repeat and foldover remainders search
distinct subsets for minimum v and apply the loss tie-break within 0.1%
of the best v. A deficient starting design can return a diagnostic sheet alone.
Search results establish neither global optimality nor infeasibility.

Compute both parts of each loss from the singular value decomposition
X = USVᵀ. Let uᵢ be row i of U, hᵢ = uᵢᵀuᵢ its leverage and zᵢ = VS⁻¹uᵢ. By the
[Sherman–Morrison update](https://doi.org/10.1214/aoms/1177729893), losing
run i raises v by (cᵀzᵢ)² / (1 − hᵢ).

It also adds ‖zᵢ‖² / (1 − hᵢ) to the trace of M⁻¹. The smallest singular value
of the remaining rows is at least the inverse square root of the new trace.
Rank survives when this bound exceeds 100 times the
[singular value cutoff](#precision-and-loss) of X, which is never below the
cutoff of the remaining rows. Otherwise refit those rows as in the reported
losses and take both the rank and the variance from the refit.

Sum (uⱼᵀuᵢ)² over the other rows j to get hᵢ(1 − hᵢ) without cancellation.
With as many rows as columns, every loss reduces the rank. With only one
proposed run, every choice leaves the same rows after its loss. Compare those
choices by the targeted criterion alone.

A fixed limit on 1 − hᵢ cannot replace this rule. For a condition number κ and
machine epsilon ε, rounding leaves about (εκ)² after a true rank loss.
Neighboring settings can give a smaller true value in a well-conditioned X.
For example, two original runs at 9,999,999 and 10⁷ on a range from 0 to 10⁷
leave 5 × 10⁻¹⁵ for an added run at 0. The original runs still separate the slope.

Score the decimal settings in canonical row order. The supplied `seed`
only shuffles execution order. Each run retains its one-based `standard_order`.
For `placement = spaced`, place m centers in n positions at zero-based
floor((2i + 1)n / (2m)) for i from 0 through m − 1.

### Precision and loss

Use singular values above the largest times machine epsilon times the larger
dimension of X. Residual degrees of freedom equal n minus rank.
A row or coefficient is estimable when its null-space projection has norm
at most 10⁻¹². See Golub and Van Loan, *Matrix Computations*, fourth edition,
section 5.4.1.

For each numeric fit, version 7 limits the condition number of the retained
subspace to 100. Divide the largest retained singular value of X by the
smallest. Discarded directions do not count, so exact aliases can still
leave estimable terms. The limit is a planner policy. Rounding in a
near-collinear basis can exceed the projection tolerance and distort
standard errors and power.

Above 100, return a conditioning warning and null scores for the affected
baseline, proposal or alternative block. An unscored proposal has no
efficiency bounds and cannot be adopted. Score other fits independently.
For example, two prior settings at 99.999 and 100 on a 0–100 axis can
support a precise slope after adding a run at 0 in the same block.

For a main-effects reference, use X1 = (1, −1, 0, −1, 1, −1, −1, 1)
and X2 = 0.0052 × (13, −10, 0, −7, 13, −7, −13, 10). With unit noise
and unit X1 effect, the X1 standard error is 1.900882894873 and maximum
variance inflation is 24.841820987654 within 10⁻¹⁰ relative error.
The noncentral F reference gives power 0.071773297656 within 10⁻¹⁰
absolute error. Changing the X2 multiplier to 0.005 raises the condition
number above 100 and withholds the scores.

For full rank, multiply each factor term’s centered sum of squares by its
diagonal of M⁻¹ to obtain its variance inflation factor.
Project omitted pairwise products onto X as in [Effects](study-effects.md).
Count residual norms within 10⁻¹² of the product norm in relative terms
as exact aliases. Report the largest absolute target shift per unit omitted
coefficient, taking shifts through 10⁻¹² as zero and breaking ties within
10⁻¹² by factor order.

Target standard error is σ√(cᵀM⁺c) when estimable. Assuming independent
normal errors, power sums both noncentral t tails outside the central
two-sided 5% test limits. Divide `effect` by the coefficient SE for numeric
designs or `contrast_size` by the full contrast SE for mixed designs to get
the noncentrality. Withhold power without positive residual degrees of freedom or a finite
calculation. See Montgomery, *Design and Analysis of Experiments*, eighth
edition, chapters 3 and 10.

For a finite absolute noncentrality of at least 10(1 + t), with t the
positive critical value, power rounds to one in binary64. Failing to reject
then requires a standard normal deviation of at least 10 against the signal
or a residual SD above 10σ. With d ≥ 1 residual degrees of freedom, the
chi-square moment generating function bounds the latter probability by
(100 exp(−99))^(d/2). Adding the normal tail gives less than 4 × 10⁻²¹.
This bound avoids evaluating noncentral t tails outside their numeric range.

Refit after losing each single proposed run, including a center. Keep all
prior rows, the original coding and every block column through each deletion.
Equivalent deletions of replicates share a calculation.
Report target estimability and full rank separately across all losses.
Worst power requires full rank and available power for every deletion.

If a deletion exceeds the conditioning limit, keep the intact scores and
the single-loss rank check. Warn and withhold worst-loss power and target
estimability unless another loss already establishes a non-estimable target.

For mean responses, use σ√(xᵀM⁺x) on an equally weighted grid of corners
and origin, adding distinct axial points for quadratics. This grid evaluates
precision even between steps. Report center precision when estimable.
Mean, median, 90th percentile and maximum require the whole grid.
Quantiles interpolate at zero-based position p(n − 1) following Hyndman
and Fan (1996), type 7. These errors describe means, excluding future run noise.

For a 3 × 3 grid at −1, 0 and 1 plus one extra center, use the full quadratic,
σ = 2 and first square magnitude 3. The standard error is 1.30930734.
Independent noncentral F calculations give power 0.41710973 and worst
single-loss power 0.27465943.

In a 12-run Plackett–Burman screen using the first eight columns and
X2 × X3, losing responses 4 and 11 leaves rank 9 of 10. At unit noise
and coefficient magnitude one, repeating both losses in a separate block
gives rank 11 of 11, one residual degree of freedom and power 0.079905.
Six distinct foldovers in that block give five residual degrees of freedom,
power 0.844215 and worst single-loss power 0.665545.

### Common-pool efficiency bounds

Every proposal uses the union of the search grid and all nonreserved settings
offered by any sheet. The `pool` label names the base grid and `pool_size`
counts distinct coded points in the union. Hold prior contributions and
reserved centers fixed with information H. Competitors assign nonnegative
fractional weights totaling k remaining runs across this pool, all in the
proposed block. Omit bounds for additions consisting entirely of centers.

Let B = M⁻¹ for the proposal, p its model width, W the average prediction-row
outer product and L(G) = tr(GH) + k maxₓ xᵀGx over the pool.
For competitor information N, tr(GN) ≤ L(G).
The bounds use design sensitivities as in
[Kiefer and Wolfowitz (1960)](https://doi.org/10.4153/CJM-1960-030-4) and
[Elfving (1952)](https://doi.org/10.1214/aoms/1177729442).

- D efficiency is at least p / L(B) by the arithmetic–geometric mean inequality on the eigenvalues of B¹ᐟ²NB¹ᐟ².
- I efficiency is at least tr(BW) / L(BWB) by Frobenius Cauchy–Schwarz.
- Target efficiency is at least cᵀBc / L(BccᵀB) by Cauchy–Schwarz.

These lower bounds cover full-rank fractional competitors, including limits,
and therefore full-rank integer designs in the pool. They do not order true
efficiencies or bound the compound score, power or loss sensitivity.

Treat the binary64 model rows as exact. Clear powers of two, use
[Bareiss elimination](https://doi.org/10.2307/2004533) and round each ratio
downward. Withhold bounds without full rank or positive definite information.
Also withhold them when p² times the combined design, pool and prediction
row count exceeds 1,000,000 or p times the maximum scaled design or pool
entry bit length exceeds 2,048.

## Mixed design catalog

Use a planned experiment without active planned units or home runs.
Leave `block_label` unset. Follow-ups, repairs and
[run count sizing](design-sizing.md) require all factors to be numeric.

Supply one through four numeric axes and a `categorical` object with its
`factor_id` and all two through six current `levels` in allocation order.
Labels are unique, exact strings. For example, `"01"` and `"1"` denote distinct
levels. A changed label set requires a fresh request. A missing or retired
factor has the same visibility rules as a numeric axis.

Version 1 compares complete crossings of standard layouts with the labels.
See the [NIST design catalog](https://www.itl.nist.gov/div898/handbook/pri/section3/pri33.htm)
and [mixed factors in JMP](https://www.jmp.com/content/dam/jmp/documents/en/support/jmp161/doe-guide.pdf#page=92).
The numeric range, capacity, reserve, center count, seed and placement rules
above apply. Each row represents one independent unit.

- `crossed_factorial` uses every numeric corner. For a quadratic, use this
  layout only on one numeric axis and require at least one center.
- `crossed_face_centered_ccd` uses all corners followed by positive and
  negative axial points on two or more numeric axes.
- `crossed_box_behnken` uses the 12 edge midpoints on three numeric axes
  when the request includes centers.

The last two layouts require all numeric midpoints to be legal and storable.
Mixed quadratics require them too. Visit corners and edges in lexicographic
order with the label changing fastest. Require a full non-center crossing,
then cycle the same order to fill the non-center budget. Cycle labels from
the start again for the reserved centers. Each center uses the exact numeric
midpoints and one real label already present in non-center runs.

Order affects the allocation when a cycle is incomplete. Shuffle execution
only after assigning the settings. An empty proposal list means no catalog
crossing fits the budget. Other allocations can exist.

### Model and target

Use the [Effects treatment rows](study-effects.md#linear-model-coding-and-model-selection)
for the proposed settings with explicit numeric coding and an intercept.
The reference label follows the Effects level order. For interactions include
all two-factor products or just the selected pair, keeping every column for
that pair. The full quadratic adds all interactions and one shared square
per numeric axis. It has no category squares or category-specific curvature.

Choose one comparison before observing responses. Supply `categorical.pair`
exactly when `term` includes the categorical ID. Its two distinct labels give
the first level minus the second. Hold other numeric axes at their midpoints.
Average numeric contrasts equally across all labels, even after loss, following
[Searle, Speed and Milliken (1980)](https://doi.org/10.1080/00031305.1980.10483031).

| IDs in `term` | Signed contrast |
| --- | --- |
| Numeric X | High X minus low X |
| Numeric X and Y | X change at high Y minus X change at low Y |
| Numeric X twice | Average endpoint mean minus midpoint mean |
| Category | First label mean minus second label mean at numeric midpoints |
| Category and numeric X | X change for the first label minus X change for the second |

Mixed designs require `contrast_size`, the magnitude of the whole contrast
in the table. Only numeric previews accept the coded coefficient `effect`.
Use the same analysis scale for this difference and residual SD `noise`.
A log-scale difference is a log ratio. Both magnitudes range from 10⁻¹⁰⁰
through 10¹⁰⁰.

With fitted rows xᵢ and signed weights wᵢ, form c = Σ wᵢ xᵢ.
Changing the reference leaves its variance invariant since the model rows
and contrast transform together.

### Reading a mixed sheet

Read `mixed` on the proposal. The numeric-only `metrics` and `efficiency` are null.
This catalog omits exchange searches, optimality bounds, alias and variance
inflation scores and prediction summaries. In particular, each category has
its own midpoint mean.

- `comparisons[0]` identifies the target. Its `target_points` give labels,
  numeric codes and signed weights. Codes −1, 0 and +1 denote low, midpoint
  and high, including model evaluations between legal steps.
- Other comparisons diagnose estimability and precision. Empty `levels` use
  equal label weights. One label gives its own numeric change. Two labels give
  a directed difference. The target pair keeps its requested direction.
  Other pairs subtract the earlier label in allocation order from the later one.
- The `at` map fixes one numeric axis low or high for a category
  difference. An empty map leaves all unused axes at midpoint.
- `intact` and each loss assessment give rank, residual degrees of freedom
  and `standard_errors` in comparison order. Use the
  [SVD and SE rules](#precision-and-loss) with the full contrast vector c.
  Null marks a non-estimable contrast. A contrast can survive a rank loss.
- `target_pointwise_power` uses the two-sided 5% noncentral t test above
  only for the prespecified target, with full rank, positive residual degrees
  of freedom and finite power. Assume a correct model and independent normal
  errors of common SD. The diagnostic pairs carry no tests, family thresholds
  or simultaneous coverage. Power excludes selection and joint success.
- With two labels, the one-degree-of-freedom interaction test compares
  the two slopes. With three or more, Effects tests the interaction as a
  group. Adjusted label comparisons can omit the chosen pair under a
  control or best-condition plan. Pointwise power omits those adjustments.
- For each distinct `settings` map, `one_run` drops one replicate and
  `all_runs` drops the whole group. They coincide for a singleton. Keep
  the original columns, coding, label weights and target throughout.
- Read `target_support` in target point order and
  `support_after_all_runs_lost` for the removed setting. A mean outside
  the row space is `not_estimable`. Otherwise use the
  [Effects support rule](study-effects.md#response-surfaces-predictions-and-confirmation-runs).
  Every label and both global endpoints remain after one setting loss.
  Leverage above the retained maximum times (1 + 10⁻⁹) marks
  `hidden_extrapolation`. Other means are `tested` or `untested` according
  to presence in the retained rows.

The 128-run limit bounds each sheet to 129 SVDs including the intact fit.
Each distinct setting costs one deletion plus a second only for repeated
settings. At most three sheets fit, each with at most 36 model columns and
229 comparisons.

The preview saves no coding or model. Reproducing a sheet
in Effects requires explicit numeric coding and the same model terms. A
single selected product requires a plan that supports `interaction_factor_ids`.
Fitting every product can change residual degrees of freedom and power.

Loss describes missing observations under fixed assumptions. For an executed
unit with a current but missing response value, Effects omits the value.
It refuses a rank-deficient requested fit even if the target contrast remains
estimable. Stale or uncomputed responses withhold
the read. An unexecuted planned setting without a contributing match can
instead trigger `empty_cell` before fitting, even if a midpoint restores rank.

### Independent reference

Cross A, B and C with X at −1 and +1 twice. Fit label, X and their interaction.
Use σ = √0.5 and `contrast_size` 2 for the C minus A difference of X changes.
The [reference tests](../../backend/tests/test_design_planner_mixed.py)
also reorder and rename A, B and C to `"1"`, `"10"` and `"01"`.

| Rows retained | Rank | Residual df | Target SE | Pointwise power |
| --- | ---: | ---: | ---: | ---: |
| All 12 | 6 | 6 | 1 | 0.39106067 |
| Lose one C high | 6 | 5 | 1.11803399 | 0.30712717 |
| Lose both C high | 5 | 5 | Unavailable | Unavailable |
| Also include one C midpoint | 6 | 5 | 1.87082869 | 0.14158698 |

Without C high or a midpoint, the B minus A change and C minus A at low
survive. The C change and C minus A at high fail. With the midpoint,
C high requires extrapolation. To reproduce the four cases in base R,
use the original treatment columns, append the contrast for the rank check
and compute power from the equivalent one-degree-of-freedom noncentral F test.

```r
d <- expand.grid(rep=1:2, x=c(-1,1), g=factor(c("A","B","C")))
X <- model.matrix(~g*x, d)
w <- X[12,] - X[10,] - X[4,] + X[2,]
mid <- (X[12,] + X[10,])/2
for (M in list(X, X[-12,], X[1:10,], rbind(X[1:10,], mid))) {
  r <- qr(M)$rank
  df <- nrow(M) - r
  se <- power <- NA
  if (qr(rbind(M, w))$rank == r) {
    keep <- qr(M)$pivot[seq_len(r)]
    se <- sqrt(0.5 * drop(crossprod(w[keep], solve(crossprod(M[,keep]), w[keep]))))
    if (r == ncol(M)) power <- pf(qf(.95,1,df), 1, df, (2/se)^2, lower.tail=FALSE)
  }
  print(c(rank=r, df=df, se=se, power=power))
}
```

For a one-axis quadratic with two runs at each of low, high and midpoint
per label, set σ = 1. The curvature SE is 0.5. Removing one C midpoint
gives 0.53708616 and removing both gives 0.61237244.

## Adopt a reviewed sheet

A workspace scientist can send
`POST /api/experiments/{experiment_id}/design-proposals/apply`.
Send the preview or sizing ETag in `If-Match` and supply an `Idempotency-Key`.
For a fixed count, send these four fields.

| Field | Value |
| --- | --- |
| `request` | The same numeric or mixed request used for the preview. |
| `digest` | The digest from that scientist’s preview. |
| `key` | One of the returned proposal keys, such as `repair`. |
| `reason` | A nonblank decision reason of at most 1,000 characters after trimming. |

The server regenerates the comparison from a new snapshot. It accepts a
sheet only when its scored matrix has full column rank. A saturated sheet
can still lack a noise estimate. Diagnostic sheets without scores or full
rank return `422 invalid_experiment_design`. The command accepts no rows or
overrides.

For [a qualified sizing result](design-sizing.md#review-and-adopt-a-qualifying-count),
send the sizing `request`, the selected `policy` in place of `key`, its `digest`
and the same kind of `reason`. Regeneration uses the sizing catalog and the
original goal. It runs outside the write locks. Under lock the server checks
the reviewed selection against the reloaded snapshot before staging the
ordered runs. Both commands share the transaction and replay rules below.

For a mixed initial design, compare the rank in `mixed.intact` with
`mixed.columns`. The server verifies every current category label and
the factor version. The digest covers the allocation order and the direction
of the selected contrast. Changing either requires a new preview.

The snapshot identifies the prior analysis plan, factor versions and units,
all active slots with their roles, planned settings and bindings, and each
home run with its status and data revision. It includes the catalog epoch,
active registration, response specifications, published result identities,
selected response cells and the original commitments for active validation
units. The comparison uses only the eligible observations described above.

Prepare the prior [Effects](study-effects.md) outcomes from the same snapshot.
After locking the experiment, verify the capture batches, recheck the
scientist’s access, reload the comparison inputs and verify the digest under
the run, pilot plan and catalog locks. Check capacity again with the reviewed
reserve. A missing ETag gives 428 and a stale ETag gives 412.

Changed inputs give `409 inputs_changed` with no retry delay. This includes
changes detected while verifying prior Effects results or the catalog epoch.
Review a fresh comparison before saving. A busy command can still be retried.

The preview warns when adoption replaces an explicit model selection
with all active factors. It names newly included factors and shows changes
to the model family or selected interaction. It identifies numeric axes
that switch from explicit categories or automatic coding to numeric coding.
Automatic coding can depend on the design and model. Pinning a numeric
axis can therefore change the interpretation even without an earlier
coding declaration. The saved decision retains those warnings.

One transaction appends unbound independent treatments in execution order,
writes the exact planned values and block, and saves the
[analysis plan revision](analysis-plan.md#design-adoption). Each assignment
pins the current factor version. Numeric axes use `value_numeric`. Categories
use `value_categorical`, preserving distinct labels such as `"01"` and `"1"`
even at the numeric midpoint.

Designated centers use `center_point` and other additions use `factorial`.
A repair keeps the original missing observations. Empty validation slots
and reserved capacity create no prediction. A later adoption preserves each
committed prediction.

The receipt identifies one experiment change. A matching retry returns the
original receipt, including after later edits. A different body or ETag under
the committed key gives `409 idempotency_key_mismatch`. A failed write leaves
no new capture, unit, assignment, revision, activity entry or receipt.

## Read prior decisions

Viewers can use `GET /api/experiments/{experiment_id}/design-proposals/history`
with `limit` (1–10) and `offset`. The newest decision comes first. Each entry
includes the original request, sheet, warnings, baseline, ordered unit IDs,
actor, reason, previous and new plan IDs and links to prior Effects captures.
History retains the selected response’s label, output unit and scale at
adoption, or the assumed scale when supplied without a response.
Mixed sheets keep the original labels, named comparisons and loss assessments.

A sizing decision carries `policy`, the sizing `request` with its analysis
scale, and the exact `first_found` sheet as `proposal`. It retains the
algorithm version, full contrast, assumptions, scenarios, catalog and
selected count ranges. Read the proposal metrics in scenario order.
Use the matching record revision in experiment activity for the earlier
planned values, membership and selected result IDs.

History is immutable. A later edit can retire an unbound unit. A bound unit
requires unassignment first. Neither action reverses the recorded decision.

In the [12-run screen](#precision-and-loss), adopting the two-run repair and measuring both
new runs gives 12 contributing units, one residual degree of freedom and the
single X2 × X3 product. The two original losses remain visible.
