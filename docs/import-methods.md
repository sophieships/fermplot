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

Reviewed layouts accept groups of three digits before the declared decimal separator.
A single group like `1,234` needs explicit approval before the separator is removed.
Excel stores a percentage as a fraction. A stored 0.29 displayed as 29% contributes 29
percentage points in unit `%`. Text such as `29%` already states percentage points.
Plain cells among Excel percentages are withheld. In time series,
`<0.05` and `n.d.` mark unavailable readings with their original text in the omission
report. Neither a detection limit nor zero replaces the missing value. Assays retain
non-detect evidence and numeric censoring bounds as described in [scientific methods](scientific-methods.md).

## Dates and elapsed time

Date order is resolved from the whole selected column. If day-first and month-first
give different valid dates, review shows file values and requires a choice. Two-digit years use the fixed
window 1930–2029. Midnight is 12 AM and noon is 12 PM. Paired date and time columns
supply one wall time. A paired clock labeled UTC or GMT uses that zone. Other naive
wall times require a timezone and cannot cross a
daylight-saving gap or fold without an explicit offset. A numeric Excel date counts days
in the workbook's 1900 or 1904 system. Serial 60 in the 1900 system has no real date.
Elapsed days are 24 hours each, and elapsed hours do not wrap at midnight.

## Reset controller clocks

A controller date before 1 January 2005 on the instrument or an instant more than
24 hours after upload requires review. The scientist can confirm the original dates,
leave the file out or supply a UTC start for the first affected row. The last reading
of a selected run is a reference only. A daylight-saving change within these bounds
does not trigger this review.

Subtracting the recorded instant from the supplied start gives one offset in seconds.
It applies from the affected row through the end of the recording. Earlier readings,
the source text and intervals within the shifted segment are preserved. The corrected
clock must still be chronological. A changed interval across the reset can change
which readings enter a calculation window by the full range of the data. The decision
belongs to the original file checksum. Run sources and the export manifest show the
anchor, corrected start and shift, including a zero shift for confirmed dates.
