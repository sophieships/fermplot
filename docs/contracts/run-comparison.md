# Run comparison

Treatment interpolation follows [NIST DLMF 3.3.E14][dlmf-3-3-14]. The
summary statistics follow [NIST/SEMATECH][nist-eda352] ([scale][nist-eda356]).
See the [scientific methods](../scientific-methods.md#scalar-methods) for how
these methods relate to other calculations.

Treatment lines interpolate between bracketing readings. Requested-time cells
use the nearest reading within 1 h for channels or 4 h for assays. They never
interpolate. Both exclude a series with no numeric reading at the selected quality
or a reading the alignment cannot place. With more than one usable series, both
withhold the run (`multiple_series`). Lines apply this check per panel and cells
apply it per metric. Bad readings count toward this check only when selected and
never supply a cell value.

A number excluded by the quality filter breaks a treatment line but does not
compete for the last or nearest value. A selected unreadable reading at the
winning time withholds the value. With good readings selected, a good value
of 3 at hour 1 followed by a suspect 100 at hour 2 gives 3 for both the last
value and the hour 2 cell. An unreadable good reading at hour 2 leaves both empty.
Including a run that was previously omitted can move a treatment mean by up to
the range of the contributing values. There is no fixed bound across datasets.

Each comparison fingerprint and export includes `COMPARISON_CALCULATION_VERSION`
(`backend/app/services/comparison_collectors.py`). A link saved under another
calculation asks for a refresh.

## Saved treatment comparison (`treatment_comparison:v1`)

A grouped comparison saves the numbers Compare displayed without resampling.
Saving fails if the comparison changed since review or exceeds a size limit.

- **Results** include each panel's exact time grid and lines (`n`, mean, sample
  SD, minimum and maximum), the summary and requested-time statistics, and the
  t quantile for each sample size.
- **Inputs** include the run summary behind each statistic, one cell per run for
  each requested time (the nearest reading or why it is missing), and the source
  or manual entry of every contributing acquisition.
- **Exclusions** explain why a run was left out of a panel's line or a requested
  time. The saved counts group withheld readings by quality and eligibility
  reason for each run. Individual withheld readings are omitted.

The saved inputs suffice to recompute the summary and requested-time tables.
The saved `n`, mean, SD and t quantile suffice to verify the drawn intervals.
Recomputing the grid statistics requires the original readings because the saved
comparison contains no interpolated line per run.

## Compare meeting table

`competition:v1` sorts one chosen column using full values before display rounding.
An exact tie shares its first position. Values 9, 9 and 3 rank 1, 1 and 3
highest first or 2, 2 and 1 lowest first. Withheld numbers get no position.
Mixed units prevent ranking. Source labels identify assays, probes and
calculated results. Different methods or bases also trigger the mixed source
warning even when the units match.

The last reading and its time come from the full eligible series before
chart reduction. For clock-time comparisons, order measured and unread assay
results by timestamp, even when only some samples have elapsed hours.
Minimum and maximum use the earliest matching hour.
Mean shows the observed span. An anchored column retains the requested
time, actual nearest reading and distance. A final value need not be a
harvest measurement. For both summary and requested-time readings, the file
clock label identifies unanchored source-relative hours without a declared
run origin. No value is inferred from another acquisition.

Run and response columns read current publications. Equipment columns use
the saved window, means, assumptions, skipped counts and warning from the
existing scale read. Compare does no second averaging. The Excel meeting
sheet is a snapshot of displayed columns in sorted order. Its cells are
client-supplied, independently of the scientific sheets read by the server.
Data cells allow 2,048 characters to include the equipment reference with
its assumptions and warning. Column headings allow 512 characters.

[dlmf-3-3-14]: https://dlmf.nist.gov/3.3.E14
[nist-eda352]: https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
[nist-eda356]: https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm
