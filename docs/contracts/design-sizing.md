# Run counts for a fixed contrast

A workspace viewer can request
`POST /api/experiments/{experiment_id}/design-proposals/sizing`.
Use the [initial design](design-planner.md) rules for experiment eligibility,
numeric factor identities, model, steps, run order, and refusals.
Sizing accepts only experiments whose active factors are all numeric.
Use the [mixed preview](design-planner.md#mixed-design-catalog) for a fixed count
with one categorical factor.

The same private read limit of 16 KiB applies. The read releases its
scientific snapshot before it takes a preparation slot and returns the strong
experiment ETag. It saves no settings, planned units, analysis plan or results.

## Question

Supply `capacity` up to 500, leaving at least one slot after the confirmation
`reserve` (default zero). Each proposed run is an independent unit.
Reserve units consume capacity and contribute no information. Specify one
`goal`, a probability `target` strictly between zero and one, and the
`analysis_scale` (`raw` or natural `log`). Use that scale for all differences,
widths and residual SDs. A log difference is the log of a ratio.

To size a named response, also supply its active `response_id`. The server
checks `analysis_scale` against the declared scale and returns
`response_label` and `response_unit_symbol`. A mismatch gives
`422 invalid_experiment_design`. An unknown, retired or foreign response
gives `404 not_found`. Without a response, the supplied scale is an assumption.

Use the same `term` as in the preview. Sizing takes the **contrast** in
response units. Hold other factors at their midpoints in the fitted model.

| Term | Contrast | Multiple of the coded coefficient |
| --- | --- | ---: |
| A | High minus low | 2 |
| A, B | A difference at high B minus A difference at low B | 4 |
| A, A | Average of both endpoints minus midpoint | 1 |

The high-minus-low contrast also equals the average difference over the other
factors' endpoints with equal weights. Those weights stay fixed under unequal
replication and loss.

Supply up to four residual SDs in `noise`, a `pilot`, or both. Require the pilot
assumption `independent_transferable_gaussian`. This declares a separate normal
pilot estimating the same residual variance. Supply its `sd` s, residual `df`
ν from 1 to 1,000,000 and one-sided `confidence` C between 0.5 and 1, exclusive.

After the declared SDs, check s and the upper confidence limit
s √(ν / χ²ν(1 − C)), using the lower-tail quantile. See
[Browne (1995)](https://doi.org/10.1002/sim.4780141709) and the
[NIST chi-square variance pivot](https://www.itl.nist.gov/div898/handbook/eda/section3/eda358.htm).
Coverage refers to repeated pilots. It gives no conditional guarantee among
requests that find a design in budget.

Keep the pilot out of the future fit.
Use magnitudes from 10⁻¹⁰⁰ through 10¹⁰⁰ for SDs, change, half-width and margin.

## Probability calculation

Assume a correct fixed linear model with independent Gaussian errors of
common SD σ. For n rows and p columns require full rank and d = n − p > 0.
Let c select the coefficient with the multiplier above. The true contrast
standard error is e = σ √(cᵀ(XᵀX)⁻¹c). Use the future fit's residual SD
S = σ √(V/d) with V distributed as χ² with d degrees of freedom,
independent of the normal contrast estimate. The test level is 5%.

- `detection` takes a positive `change`. Use both tails of the
  [Planner noncentral t test](design-planner.md#precision-and-loss)
  with noncentrality change / e.
- `precision` takes a positive `half_width` h. With t the 97.5th percentile
  of Student's t with d degrees of freedom, the probability that the future
  two-sided 95% confidence interval has half-width at most h is
  Pr[V ≤ d (h / (t e))²]. This is unconditional on coverage, following
  [Beal's calculation in SAS/STAT](https://support.sas.com/documentation/onlinedoc/stat/121/power.pdf#page=161).
- `equivalence` takes a symmetric positive `margin` m and a signed
  `true_difference` δ strictly between −m and m. Use two one-sided tests
  at 5% as in [Schuirmann and Phillips](https://support.sas.com/documentation/cdl/en/statug/68162/HTML/default/statug_power_details74.htm).
  The entire 90% interval must lie inside (−m, m). Given r = √V and
  w = t₀.₉₅,d r / √d, the conditional power is the positive part of
  Φ((m − δ)/e − w) + Φ((m + δ)/e − w) − 1.

  Integrate against the chi
  density up to the smaller of the zero-mass cutoff and the quantile
  with upper tail 10⁻¹⁵. Use adaptive quadrature with absolute and relative
  tolerance 10⁻¹². Withhold the probability on integration failure.

Check every single-row loss, including centers, with the original coding.
Use the [Planner variance update](design-planner.md#sheets-and-order)
and its rank rule, including the refits near the cutoff. Version 2 takes both from
the singular value decomposition of the design matrix. Version 1 used the
inverse of XᵀX.
This can change a recorded loss score and its digest even when the count
stays the same. History retains the version and scores used at adoption.

At fixed remaining degrees of freedom the largest
standard error gives the lowest probability for all three goals. For
equivalence both distances m ± δ are positive, so increasing e decreases
both conditional normal arguments. Lower the residual degrees of freedom
by one and withhold loss probabilities if any deletion loses rank or
leaves no residual degrees of freedom.

Report intact pure-error degrees of freedom as n minus the number of
distinct settings and lack-of-fit degrees of freedom as that number minus p.
See [NIST on replicated designs](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm).
These degrees of freedom describe the available checks. Power assumes the
declared model throughout. No selection, multiplicity, dependence or
informative loss adjustment applies.

## Search scope

Version 2 sweeps integer counts through the smaller of 128 and
`capacity − reserve`. At each count try eligible layouts in response order,
starting at their `base_count`. Keep the first qualifying sheet for each
question. `intact` requires every SD scenario on that sheet to pass.
`any_one_loss` requires both intact and worst-loss probabilities to pass
for every SD on one sheet. Each sheet's `metrics` follow `scenarios` order.

- For main effects and products, try the complete two-level factorial if
  it fits the 128-run limit. Also try the smallest full-rank Planner
  Plackett–Burman screen of 4, 8, 12, 16 or 20 runs smaller than the factorial.
- For quadratics require every midpoint to be legal and storable. On one
  axis use low, high and midpoint. Otherwise use all corners followed by
  the positive and negative axial points of a face-centered composite.
  For three factors also try the 12 Box–Behnken edge midpoints plus one center.
- `balanced` cycles through the base in standard order, taking any remainder
  from its start. Factorial corners and Box–Behnken edges use lexicographic
  order. For each quadratic base also try `extra_centers`, placing every
  remaining run at the joint center. Randomize execution only after scoring.

`first_found` is the lowest qualifying count found within this catalog,
or null. Other legal settings, allocations and designs can qualify earlier.
The search gives no global minimum. Each inclusive range explains how the
read treated those counts.

| Status | Meaning |
| --- | --- |
| `insufficient_df` | Too few runs for full rank and estimated variance under the loss rule. |
| `two_levels_only` | A factor has just two legal values, so its square cannot be separated. |
| `midpoint_unavailable` | The grid excludes a required midpoint. Other quadratic designs can exist. |
| `no_layout` | No catalog base fits this count. |
| `rank_loss` | Every eligible base at this count loses rank for some deletion. |
| `below_target` | Every eligible sheet fails a required probability or loses required rank. |
| `unresolved` | No sheet passed and some sheet remains undecided. |
| `qualified` | The read found a sheet meeting every requirement. |
| `after_first_found` | This question stopped at an earlier count. |
| `limit_exhausted` | Counts beyond 128 remain unchecked when the search found no answer. |

Compare before rounding. A nonfinite result or a probability within
10⁻¹⁰ of the target leaves that comparison unresolved. A definite failure
suffices to reject that sheet.

## Review and adopt a qualifying count

Each result with a `first_found` sheet includes its own `digest`. A null sheet
has a null digest. Review the ordered settings, plan changes in `warnings`,
and all scenario scores for the chosen policy. Qualification covers one
contrast under the specified model. It gives no assurance about prediction
limits or the location or performance of an optimum.

Send the original sizing request, `policy` (`intact` or `any_one_loss`),
that policy’s digest and a reason to [apply](design-planner.md#adopt-a-reviewed-sheet).
The digest binds the experiment snapshot and reviewer, request, policy,
version, assumptions, catalog, count ranges, ordered sheet, scenario scores
and warnings. Even identical allocations have separate digests. The server
repeats the sizing search and requires the same qualifying result. A changed
or missing qualification gives `409 inputs_changed`. A new fixed-count
comparison makes its own proposals and carries no sizing qualification.

For example, take three axes from −1 to 1 and fit a full quadratic. Detect
a first-axis endpoint average minus midpoint of 1.5 at SD 1 with 80% power.
Use seed 17, spaced centers and 29 slots with one reserved for confirmation.
The intact result uses 19 Box–Behnken runs including seven centers. The
protected result uses two copies of a 14-setting face-centered composite.
Its intact power is 88.22% and its worst power after one loss is 84.53%.

## Four-cell reference

Fit two factors and their product at the four corners. At SD 1 the first
counts for 80% power to detect a change of 2 are 12 intact and 13 protected.
For a 90% chance of half-width at most 1 they are 25 and 26. For 80% power
to show equivalence within ±1 at true difference zero they are 36 and 37.
Worst-loss power increases from 0.7864640589 at 36 to 0.8000330079 at 37.

At SD 1.25 the corresponding pairs are 16 and 17, 35 and 36, and 56 and 57.
The [reference tests](../../backend/tests/test_design_sizing.py) use R results
from QR fits, individual deletions and integration over the normal estimate.
