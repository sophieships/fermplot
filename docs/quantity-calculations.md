# Run and experiment calculations

## Operation definitions

In the following definitions x and y have the same reviewed unit. Division by zero refuses.

| Operation | Definition |
| --- | --- |
| `sum:v1`, `difference:v1`, `ratio:v1` | x + y, x − y, x / y on two named summaries. |
| `scale:v1`, `linear:v1` | f x on a summary, f x + b on each reading. |
| `series_ratio:v1`, `series_difference:v1` | x / y or x − y on exact sample or time pairs. |
| `change:v1`, `log_change:v1` | y − x or ln(y/x) at two exact hours. |
| `change_difference:v1` | First counter change minus second counter change. |
| `two_point_rate:v1`, `two_point_log_rate:v1` | Linear or log change divided by elapsed hours. |
| `first_reach:v1`, `episodes:v1` | First matching time or count of consecutive groups of hits. |
| `duration:v1` | Sum of adjacent intervals with both ends matching. |
| `after_peak:v1` | First strictly lower reading time after the first global maximum. |
| `viable_area:v1` | Sum [trapezoids](https://dlmf.nist.gov/3.5.i) in cell-days per volume only where both observed viability percentages qualify. |
| `area:v1` | Σ Δt (x + y)/2 over adjacent concentrations, in days for cell density. |

## Arithmetic on declared summaries

A formula copies its named definitions and evaluates them together at the current
run revision. Recompute reads corrections. Editing or deleting a source declaration
does not edit a copy. Each operand uses its own approved acquisition, quality and
window. Only observations admitted by the selected summary contribute. Exclusions
stay in the input manifest. The displayed evidence lists up to 512 readings per
operand and states how many additional rows the manifest holds.

For two summaries in the **same catalog unit**, `sum:v1` is x + y,
`difference:v1` is x − y and `ratio:v1` is x / y in catalog unit 1.
Zero divisors, incompatible units, nonfinite results, pH and absolute Celsius
temperatures refuse. `scale:v1` multiplies the summary by the declared factor.
A unitless factor preserves its unit. For optical density the factor may instead be
grams per litre per OD unit, giving g/L. These operations use the rounded scalar
values. For example, 10 g/L divided by 4 g/L gives 2.5. It does not correct
for sampling or volume changes and must not be interpreted as a reactor yield.
The maximum change to existing reported values is zero. New declarations have no
fixed magnitude bound apart from finite binary64 representation.

## Calculated series

`linear:v1` applies f x + b before summarizing. The intercept is in result units.
For example, 0.5 g/L per OD × 3 OD − 0.25 g/L gives 1.25 g/L. Negative
values remain negative. `series_ratio:v1` and `series_difference:v1` apply
the ratio and difference rules above to unique pairs of eligible observations.
Two assays pair on physical sample ID. Otherwise pairing requires identical times
on the same source-relative clock or run clock. Distinct absolute-time acquisitions require
equal UTC instants, even if the displayed native hours coincide. Unpaired and ambiguous points
are listed and excluded. A zero divisor refuses the summary. There is no time
tolerance. The chosen summary operates on calculated points only.

The calculated series is evidence of a declaration, never a measurement channel.
All selected observations contribute before limiting the displayed evidence to
the first and last 256 rows per table. The manifest retains the source records.
A window above 100,000 rows per input refuses to bound working memory. A correction
marks the old result stale. Recompute rebuilds the series from the new snapshot.
These operations have no effect on previously reported values.

## Two named readings

`change:v1` returns y₂ − y₁ at the two exact hours of a nonempty interval.
`log_change:v1` returns ln(y₂) − ln(y₁) for positive observations in a
ratio-scale unit. `two_point_rate:v1` and `two_point_log_rate:v1` divide
those respective changes by t₂ − t₁ in hours. No fit or confidence interval
is implied. Missing or tied endpoints refuse and interior observations never
replace endpoints. `change_difference:v1` subtracts two such linear changes
in the same unit using each counter's own endpoints. A reset is not corrected.

For 2 g/L at 1 h and 8 g/L at 3 h the change is 6 g/L, the rate is 3 g/L/h
and the log rate is ln(4)/2 = 0.693147 per hour. Only new declarations use
these calculations. Existing regression slopes change by zero.

## Observed threshold events

Order distinct measured times within the selected window. `first_reach:v1`
reports the earliest qualifying observation in native hours. `episodes:v1`
counts groups of consecutive hits, including a group already in progress
at the first reading. The condition is explicitly >, ≥, < or ≤. `duration:v1`
sums the widths of adjacent intervals with **both** endpoints qualifying.
It does not estimate crossing times or extend past the observed span.
A gap over the declared maximum refuses duration and area, including the gaps from
the requested edges to the first and last observations. The reported span uses
observations only. A file-relative time names the originating file clock. `after_peak:v1` reports
the first strictly lower observation after the first global maximum, skipping
a plateau. No hit means zero episodes but no first time. Missing, withheld,
untimed, censored or repeated observations in the window refuse the sequence.
Existing values change by zero.

## Concentration integral without volume

`area:v1` uses the balance kernel's trapezoid step on measured concentrations
alone. The area is Σ (tᵢ₊₁ − tᵢ)(cᵢ + cᵢ₊₁)/2. Linear variation between
readings is explicit. The span begins and ends at observed times inside the
window. There is no extension to the window edges. Require at least two
readings, the same completeness checks as duration, and a maximum gap in hours.
For viable cell density, divide by 24 for cell-days per volume. For example
2, 4 and 6 million cells/mL at 0, 12 and 36 h give (36 + 120)/24 = 6.5
million cell-days/mL. The result needs no volume. Existing volume-based
balances and their reported values change by zero.

## Integral with a viability condition

Use `area:v1` for a time window alone. For `viable_area:v1`, pair measured
viable cell density with cell viability in percent by the same sample or an
exact shared time. Apply the same window and quality choices. Refuse missing,
duplicate, unmatched or excluded observations, invalid percentages and gaps
over the declared maximum, including uncovered edges. Keep only trapezoids
whose two endpoints meet the percentage condition. No interpolation of the
condition, multiplication by viability or assumed volume. No qualifying pair
means no result. Return the included and total interval counts.

For 2, 4 and 6 million cells/mL at 0, 12 and 36 h and viability 95%, 90%
and 80%, a minimum of 90% admits just the first 12 h. The integral is
12 × (2 + 4) / 2 / 24 = 1.5 million cell-days/mL.
