# Initial designs, follow-ups and repairs

A workspace viewer can compare run sheets with
`POST /api/experiments/{experiment_id}/design-proposals/preview`.
The read checks one snapshot and releases it before searching.
The search uses the shared interactive preparation allowance.
It saves no planned units, [analysis plan](analysis-plan.md) or results.
The response includes the experiment ETag. The digest covers that ETag,
the reviewer and workspace, the validated request with defaults, the prior
design and response evidence, and every proposal in execution order.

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

The request must name every active factor exactly once. All must be numeric.
A hidden experiment or unknown, retired or foreign factor or response returns `404 not_found`.
The request body limit is 16 KiB.

Each factor supplies a decimal `low`, a greater `high` and an optional positive
`step` that divides the span exactly. Steps start at the low endpoint.
Planned factor values must fit the storage limits of 38 digits and 18 fractional
places. Subtract the midpoint and divide by the half-range in decimal before
converting to binary64. The requested endpoints always code as −1 and +1.
A narrower proposed range triggers a warning because [Effects](study-effects.md)
can code it differently.

The proposed `count` includes `centers` and cannot exceed 128.
The confirmation `reserve` consumes capacity without allocating runs.
Require `existing_count + count + reserve ≤ capacity ≤ 500` and a storable
joint midpoint on the grid for any centers. Initial designs need at least
two non-center runs. A follow-up can add a single observation or only centers.

Only the reserved center runs carry the center role. Repeats, foldovers and
repairs keep their treatment role even at the new ranges’ joint midpoint.

Withhold scores if any factor lacks two distinct planned non-center values
across the original design and additions. Each original model unit must have
complete planned settings within the requested ranges and use the current
units of measure. Recorded settings never fill gaps.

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

## Prior information and missing values

Omit `response_id` to count every eligible planned unit as fixed information,
including units awaiting execution. Supply an active `response_id` to count
only runs with a current numeric value for that response. `contributing_count`
gives the number of fixed rows. Use `response_scale` for both the assumed
noise and coefficient size. Zero counts on the raw scale. A log response
requires positive results and assumptions on the natural-log scale.

A stale, uncomputed or unavailable result on an eligible run requires a refresh.
Resolve ambiguous or incompatible outcomes first. Apply the [Effects censoring
rule](study-effects.md#experimental-units-and-inputs) before treating an
observation as numeric or missing. For example, a left-censored limit below
an observed maximum cannot change that maximum. Other responses and excluded
runs do not block a comparison.

- `pending_unit_ids` lists eligible slots without a bound run.
- `missing_unit_ids` lists executed units with a current missing outcome for
  the selected response, in planned order. Losing a replicate counts even
  when another run at that setting has a value.
- `missing_settings` lists distinct exact settings among those losses that
  have no contributing replicate in any block.

Each sheet assumes every proposed run yields a value. Withhold scores when
an existing model block would still lack a result or a pending setting would
still have no value anywhere. Executed missing units can remain unmeasured
at individual settings. The comparison checks statistical rank separately.

## Blocks and prediction

Use `block_label` to assign all additions to one execution block. Omission
or null selects the unlabeled group. Allow at most twelve blocks including
the additions. Append an indicator for each other block in lexical order.
This fixed additive model assumes a common shift across settings as in
[Effects](study-effects.md#linear-model-coding-and-model-selection).
`shared_settings` counts distinct settings shared directly with contributors.

`baseline` scores the fixed rows alone and is null without contributions.
Predict in `prediction_block`, the requested execution block. For an unseen
block the baseline uses its first observed block as reference and omits
prediction errors. The baseline has no proposed losses.

When every original block contributes, `alternative_phase` scores the same
additions in a separate block if the request joins an existing block, or in
the first observed block if the request starts a new one. Predict in that
alternative block for this comparison. `alternative_label` describes the change.

## Sheets and order

Match the requested count and center allocation to two-level factorials,
Plackett–Burman screens, face-centered central composites and three-factor
Box–Behnken designs. See the [NIST design catalog](https://www.itl.nist.gov/div898/handbook/pri/section3/pri33.htm).
Definitive screens use a conference matrix, its negative and centers
following [Xiao, Lin and Bai (2012)](https://doi.org/10.1080/00224065.2012.11917877).
Omit layouts requiring unavailable midpoints and singular Plackett–Burman
sheets for a quadratic model.

Offer `surface_points` for a follow-up of two axial points per factor on
two or more axes. `repeats` uses distinct original non-center settings.
For a [mirror foldover](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3381.htm),
subtract each original coordinate from the sum of its requested endpoints.
Both sheets use complete copies of the eligible set and a distinct subset
for any remainder. A previous treatment at the new midpoint stays a treatment.

The `repair` sheet replaces each missing observation at its exact original
setting when the count fits. Keep duplicate losses. Count losses at the joint
midpoint toward the requested centers first, then add any extra centers.
Pending slots remain separate.

Retain historical points between new steps in
the original design at their exact values. They cannot supply repeats or
foldovers. Omit the repair sheet if any replacement falls off the grid.

Version 4 searches corners with replication. For quadratics cross the endpoints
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
of the best v. The [Sherman–Morrison update](https://doi.org/10.1214/aoms/1177729893)
treats one minus leverage at or below 10⁻¹² as rank loss during search.
A deficient starting design can return a diagnostic sheet alone.
Search results establish neither global optimality nor infeasibility.

Score the decimal settings in canonical row order. The supplied `seed`
only shuffles execution order. Each run retains its one-based `standard_order`.
For `placement = spaced`, place m centers in n positions at zero-based
floor((2i + 1)n / (2m)) for i from 0 through m − 1.

## Precision and loss

Use singular values above the largest times machine epsilon times the larger
dimension of X. Residual degrees of freedom equal n minus rank.
A row or coefficient is estimable when its null-space projection has norm
at most 10⁻¹². See Golub and Van Loan, *Matrix Computations*, fourth edition,
section 5.4.1.

For full rank, multiply each factor term’s centered sum of squares by its
diagonal of M⁻¹ to obtain its variance inflation factor.
Project omitted pairwise products onto X as in [Effects](study-effects.md).
Count residual norms within 10⁻¹² of the product norm in relative terms
as exact aliases. Report the largest absolute target shift per unit omitted
coefficient, taking shifts through 10⁻¹² as zero and breaking ties within
10⁻¹² by factor order.

Target standard error is σ√(cᵀM⁺c) when estimable. Assuming independent
normal errors, power sums both noncentral t tails outside the central
two-sided 5% test limits. Noncentrality equals `effect` divided by standard
error. Withhold power without positive residual degrees of freedom or a finite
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

## Common-pool efficiency bounds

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

## Adopt a reviewed sheet

A workspace scientist can send
`POST /api/experiments/{experiment_id}/design-proposals/apply`.
Send the preview ETag in `If-Match` and supply an `Idempotency-Key`.
The body has four fields.

| Field | Value |
| --- | --- |
| `request` | The same quantitative request used for the preview. |
| `digest` | The digest from that scientist’s preview. |
| `key` | One of the returned proposal keys, such as `repair`. |
| `reason` | A nonblank decision reason of at most 1,000 characters after trimming. |

The server regenerates the comparison from a new snapshot. It accepts a
sheet only when its scored matrix has full column rank. A saturated sheet
can still lack a noise estimate. Diagnostic sheets without scores or full
rank return `422 invalid_experiment_design`. The command accepts no rows or
overrides. A [sizing result](design-sizing.md) has a separate search and
cannot serve as a reviewed comparison.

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
reserve. A missing ETag gives 428 and a stale ETag gives 412. Changed inputs
give `409 inputs_changed`. Review a fresh comparison before retrying.

One transaction appends unbound independent treatments in execution order,
writes the exact planned values and block, and saves the
[analysis plan revision](analysis-plan.md#design-adoption). Designated centers
use `center_point` and other additions use `factorial`. A repair keeps the
original missing observations. Empty validation slots and reserved capacity
create no prediction. A later adoption preserves each committed prediction.

The receipt identifies one experiment change. A matching retry returns the
original receipt, including after later edits. A different body or ETag under
the committed key gives `409 idempotency_key_mismatch`. A failed write leaves
no new capture, unit, assignment, revision, activity entry or receipt.

## Read prior decisions

Viewers can use `GET /api/experiments/{experiment_id}/design-proposals/history`
with `limit` (1–10) and `offset`. The newest decision comes first. Each entry
includes the original request, sheet, warnings, baseline, ordered unit IDs,
actor, reason, previous and new plan IDs and links to prior Effects captures.
Use the matching record revision in experiment activity for the earlier
planned values, membership and selected result IDs.

History is immutable. A later edit can retire an unbound unit. A bound unit
requires unassignment first. Neither action reverses the recorded decision.

In the 12-run reference above, adopting the two-run repair and measuring both
new runs gives 12 contributing units, one residual degree of freedom and the
single X2 × X3 product. The two original losses remain visible.
