# Reading time-series exports

## Unassigned channels

A channel without an assigned metric belongs to the same workspace, source
mapping and acquisition as any other channel. Its private column label never enters
the shared catalog. PostgreSQL requires the source mapping and forbids a metric
version, unit binding, review or evidence until reprocessing assigns the metric.
Only the run plot and export include those channels. A saved layout decision is
scoped to the source workspace and the parser, header, column and units.
Only active files contribute reusable mappings and suggestions. Leaving a suggested
metric's unit unset saves no unit rule. The catalog still determines whether the
reading can be used in calculations. Choosing a metric explicitly requires a unit.

## Untimed sample readings

Untimed sample or well readings stay on the sample import association with their
original source rows, labels and units. This scopes replacement to a single source
generation. Another file that dates the same physical sample cannot turn the untimed
values into timed results. The run snapshot bounds the table like other companions
and the export streams all readings. Removal and restore previews count each untimed
cell as a reading even when another file keeps the sample in the run.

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
whole source channel. Absolute bounds stay on the instrument clock when the run
origin moves. Elapsed bounds remain in hours. A gap that only touches a window
edge does not overlap it because both neighbors are measured. A duplicate timestamp
could place one more reading exactly at the edge. Without a bound on that value
there is no finite bound on the effect. A channel with no placed readings is
matched by metric, as are earlier imports without source-specific intervals.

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
numeric censoring bounds. A non-detect or explicit missing marker such as `#N/A`
keeps its text and time. An empty cell supplies no endpoint candidate. Compare
reports the count of skipped results. A missing final sample leaves the final
value empty even if an earlier sample has a number. The nearest-time comparison
also checks unread readings before selecting a value. A non-detect with no numeric
limit counts as an unknown left limit for a study. A measured endpoint supersedes
an earlier limit for last-value and event methods evaluated from version 7 onward.
Earlier stored results keep the stricter censoring check.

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
If no timestamped source remains, the derived zero is cleared. Samples and phase
bounds recover their supplied hours. Hours computed only from the former origin
are cleared. Gaps in withdrawn files no longer block live results. Saved results retain
their original input revision. See [source history](architecture.md#ingestion-layers-channel-rows-and-curation).

## Comparing daily exports

A scientist can check a newer time-series file against an existing source. Matching
requires the same interpretation, columns, metrics and units. The comparison uses each
column's original instant or elapsed hour and its recorded sample ID, when present.
A different sample at the same time counts as a missing reading and a new one.
Changes to the reported value, value condition or instrument quality leave the
previous reading's corrections with the previous file. This applies even when
the displayed numbers are equal. A change in a tag's reported unit invalidates
the prior mapping even when the headings are unchanged.
Repeated times in one column cannot be paired unambiguously. The review counts
additions, omissions and changes, and shows old and new values for the first 200 changes. Confirmation either
keeps both acquisitions or withdraws the earlier generation and reapplies point edits,
quality marks and deviation notes only to unchanged readings. Kept column mappings
follow the interpretation. A declared clock alignment stays with the old source.
Restoring a replaced file withdraws its replacement in the same command.

Moving a file locks both runs in ID order, imports the original bytes with the stored
interpretation into the destination and withdraws the original generation. Both run
revisions change together. The original source keeps its run-specific curation.
Restoring it reverses the move across both runs.

Reading a source again with a different approved profile or time zone reuses the
retained upload. Its new interpretation has a separate identity. The old generation
and its corrections stay recoverable. For a small file, a failed read rolls the change back.
A time zone change includes other assay files connected through shared samples, so
the affected files can be read and restored together.

For a large file the review warns that confirmation withdraws the original and
queues a normal ingestion job in the same transaction. Growing exports are estimated
at the earlier file's readings per byte. Kept mappings follow the same layout.
Corrections, exclusions, notes, pins and alignment stay with the earlier source.
After the worker finishes or fails the scientist can restore the previous generation.
The interim revision has no readings from either version.

## Repeated sample results

A sample ID that recurs at different times can name a series. For example,
alternating rows for Flask A and Flask B at hours 0 and 2 prompt a series choice.
A different sample ID at every time needs no such choice. When a workbook
groups columns under a merged heading, the label below that heading identifies
the sample column. Splitting the workbook by vessel keeps each selected row's
sample ID when the sample column is unambiguous.

Two results compete only when the sample, time and every other label match
and both rows hold a number for the same analyte. Complementary columns contribute
their own results. Different detectors or methods retain separate readings.
Assays without repeat labels use source order to distinguish these results.
The reader keeps the first copy of an identical row, including rows with missing or censored results. A conflict
requires a choice among the source rows. The choice is tied to the recorded rows and
their contents. A changed result needs a new decision.

A repeated row is listed separately from a measurement gap because its replacement
is known. Replicates with distinct labels and samples with distinct IDs retain their
own readings. Different anonymous readings at one time also remain separate. Excel
dates so close that they round to the same instant still require a more precise export.

## Reset controller clocks

A controller date before 1 January 2005 on the instrument or an instant more than
24 hours after upload requires review. The scientist can confirm the original dates,
leave the file out or supply a start in the upload time zone for the first affected row. The last reading
of a selected run is a reference only. A daylight-saving change within these bounds
does not trigger this review.

Subtracting the recorded instant from the supplied start gives one offset in seconds.
It applies to each affected clock column until its recorded dates are plausible
again, separately for each tag or vessel. The review uses the same upload cutoff
even if the import runs later. Split the file at a second reset. For elapsed times
that restart or ordinary dates that go backward, split at the indicated row or
use a column that names the run.
For samples and ambr files, correct the export before importing. Earlier readings,
the source text and intervals within the shifted segment are preserved. The corrected
clock must still be chronological. A changed interval across the reset can change
which readings enter a calculation window by the full range of the data. The decision
belongs to the original file checksum. Run sources and the export manifest show the
anchor, corrected start and shift, including a zero shift for confirmed dates.
