# Reading time-series exports

## Unassigned channels

A channel without an assigned metric belongs to the same workspace, source
mapping and acquisition as any other channel. Its private column label never enters
the shared catalog. PostgreSQL requires the source mapping and forbids a metric
version, unit binding, review or evidence until reprocessing assigns the metric.
Only the run plot and export include those channels. A saved layout decision is
scoped to the source workspace and the parser, header, column and units.

## Untimed sample readings

Untimed sample or well readings stay on the sample import association with their
original source rows, labels and units. This scopes replacement to a single source
generation. Another file that dates the same physical sample cannot turn the untimed
values into timed results. The run snapshot bounds the table like other companions
and the export streams all readings.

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

## Dates and elapsed time

Date order is resolved from the whole selected column. If day-first and month-first
both fit and give different dates, review shows file values and requires a choice.
Two-digit years can also appear first. Dates without a clock start at midnight. Two-digit years use the fixed
window 1930–2029. Midnight is 12 AM and noon is 12 PM. Paired date and time columns
supply one wall time. A paired clock labeled UTC or GMT uses that zone. Other naive
wall times require a timezone and cannot cross a
daylight-saving gap or fold without an explicit offset. A numeric Excel date counts days
in the workbook's 1900 or 1904 system. Serial 60 in the 1900 system has no real date.
Excel serial dates are inferred only from 2000 onward. Smaller numeric clocks require
a unit. Two-part elapsed times follow a heading such as `mm:ss` or `h:mm`. Without
a unit, review asks which pair was recorded. When a column mixes two and three
parts, review checks the two-part values separately. Three parts always mean hours,
minutes and seconds. A numeric time column wholly in the Unix seconds or milliseconds
range for 2000 through 2100 uses UTC. For date headings in a delimited file, numbers
from 36526 to below 100000 also offer the Excel 1900 calendar. Elapsed days are 24 hours each, and
elapsed hours do not wrap at midnight.

Single-segment, tab-separated LabVIEW exports with a relative time axis use elapsed
seconds. Comments remain in the source report. A disconnected probe marked `-9999`
in this format supplies no numeric value.

## Withdrawing and restoring files

Taking out or restoring a file recomputes derived time zero from the earliest remaining
timestamped source. Elapsed-only measurements and declared origins stay fixed. Other
timestamped readings and sample times shift by the full difference between origins.
If no timestamped source remains, the derived zero is cleared. Saved results retain
their original input revision. See [source history](architecture.md#ingestion-layers-channel-rows-and-curation).

## Repeated sample results

A sample ID that recurs at different times can name a series. For example,
alternating rows for Flask A and Flask B at hours 0 and 2 prompt a series choice.
A different sample ID at every time needs no such choice.

Two results compete only when the sample, time and every other label match
and both rows hold a number for the same analyte. Complementary columns contribute
their own results. Different detectors or methods retain separate readings.
Assays without repeat labels use source order to distinguish these results.
The reader keeps the first copy of an identical result. A conflict
requires a choice among the source rows. The choice is tied to the recorded rows and
their contents. A changed result needs a new decision.

A repeated row is listed separately from a measurement gap because its replacement
is known. Replicates with distinct labels and samples with distinct IDs retain their
own readings. Different anonymous readings at one time also remain separate. Excel
dates so close that they round to the same instant still require a more precise export.
