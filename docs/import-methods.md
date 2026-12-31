# Reading time-series exports

## Coverage and calculation gaps

A reviewed layout keeps each usable reading on its own clock. When a cell cannot be
read, the file must still yield readings on more than half the selected rows with
nonblank measurements. A tie or minority may describe a different part of the run.
Blank rows and rows outside the selection provide no evidence of coverage. A clock
restart or a change of vessel still requires a corrected layout.

The preview, run sources and every export manifest list omitted readings by reason with their
original text and coordinates. A missing timestamp cannot be localized to a calculation
window. The affected channel is therefore withheld across its full span from response and
balance inputs, run summaries, growth fits, gas and scale calculations and comparisons.
An omitted peak could otherwise lower a maximum by the entire observed range. No value
is imputed. Unaffected channels retain their original values.

## Numbers and limits

A repeat number after a bracketed unit identifies the source column. A scale such
as `OD x10` stays visible and never multiplies the reading. Air flow in `vvm`
uses an independent unit of air volume per working volume per minute. It cannot be
converted into a volumetric flow without the working volume.

Reviewed layouts accept groups of three digits before the declared decimal separator.
A single group like `1,234` needs explicit approval before the separator is removed.
Excel stores a percentage as a fraction. A stored 0.29 displayed as 29% contributes 29
percentage points in unit `%`. Text such as `29%` already states percentage points.
Plain cells among percentages are withheld. In time series,
`<0.05` and `n.d.` mark unavailable readings with their original text in the omission
report. Neither a detection limit nor zero replaces the missing value. Assays retain
numeric censoring bounds and list non-detects. Compare warns when any sample of the metric was omitted.
