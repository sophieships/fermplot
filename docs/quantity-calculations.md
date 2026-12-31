# Run and experiment calculations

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
