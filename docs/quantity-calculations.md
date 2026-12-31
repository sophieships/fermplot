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
