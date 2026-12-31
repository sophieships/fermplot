# Reading time-series exports

## Coverage and calculation gaps

A reviewed layout keeps each usable reading on its own clock. When a cell cannot be
read, the file must still yield readings on more than half the selected rows with
nonblank measurements. A tie or minority may describe a different part of the run.
Blank rows and rows outside the selection provide no evidence of coverage. A clock
restart or a change of vessel still requires a corrected layout.

The preview, run sources and every export manifest list omitted readings by reason with their
original text and coordinates. A reading with a known time but no usable value keeps
the raw text and time. It counts as missing in its window. This includes instrument
errors and comments in a value column. A row with only unreadable values still
counts against the readable majority.

If the clock is unreadable, the preceding and following times on the same clock
bound the gap when they are known and increasing. A calculation overlapping that
gap is withheld. With no such bounds, the affected channel is withheld for the
whole run. The other channels are evaluated separately.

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
numeric censoring bounds and record non-detects as text on their sample. Compare
reports the count of skipped results. A missing final sample leaves the final
value empty even if an earlier sample has a number.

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
