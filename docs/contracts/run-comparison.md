# Run comparison

See the [scientific methods](../scientific-methods.md#scalar-methods) for the
interpolation and summary statistics references.

Treatment lines interpolate between bracketing readings. Requested-time cells
use the nearest reading within 1 h for channels or 4 h for assays. They never
interpolate. Both exclude a series with no numeric reading at the selected quality
or a reading the alignment cannot place. With more than one usable series, both
withhold the run (`multiple_series`). Lines apply this check per panel and cells
apply it per metric. Bad readings count toward this check only when selected and
never supply a cell value.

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
