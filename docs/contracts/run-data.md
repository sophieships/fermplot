# Run data, comparison, and scientific queries

Read-path invariants for run time-series data (`GET /api/runs/{run_id}/data`), run comparison (`POST /api/runs/compare`), typed scientific queries (`POST /api/scientific-queries`), export bundles, and cache addressing.

## Series selection, quality, and reduction

Run data, comparison, and series queries share one detached preparation service (`backend/app/services/series_queries.py`) reading from a single repeatable-read, read-only database snapshot (`scientific-dataset-v2`).

- **Acquisition series:** each series is unique by `(run, acquisition, metric, metric_version, unit, coordinate_view)` with equal-length `times` and `values` arrays (`series_representation=acquisition-v2`).
- **Default quality filter:** `("good", "suspect")` for plots and comparisons (`bad` excluded by default); scientific responses default to `("good",)`.
- **Unavailable observations:** `value_condition` (`finite`, `nan`, `pos_inf`, `neg_inf`, `blank`, `invalid_lexical`) distinguishes non-numeric cells; non-finite values are never plotted or silently converted to zero.
- **Reduction:** when a series exceeds `max_points` (`M`, default `1,000`), reduction operates within each series independently. It preserves the first point, last point, and per-bucket minimum and maximum across `B = floor((M − 2) / 2)` buckets over the `L` interior points, using bucket bounds `floor(b · L / B)` and earliest-point tie-breaking (odd `M` returns at most `M − 1` points). Reduction returns stored points only and never interpolates, averages, or resamples.
- **Cadence and gaps:** cadence and gap break indices are computed on all selected plottable points *before* reduction so reduction cannot hide logging gaps. A gap break follows any interval strictly greater than `4 × median_interval_hours`, where the median uses linear interpolation (`percentile_cont`). Hover cards match stored points within the request tolerance without interpolating.
- **Companions:** samples, eligible assay results (with censored results separated for open-marker rendering), events (carrying `event_kind` via `event_kind_from_label:v1` and source label `event_type`), and phases read from the same snapshot.
- **Series ordering:** `POST /api/scientific-queries` preserves caller-requested `metric_ids` order (presentation order only); `GET /api/runs/{run_id}/data` treats `metrics` as an unordered filter.
- **Comparison alignment, assays, and treatments:** run mode returns sparse `series`, `assay_series`, and non-fatal `warnings`, aligning series to elapsed start, absolute clock time, or an anchor event (`event_anchor_kind` + `occurrence`, defaulting to inoculation for growth metrics via `growth_anchor_inoculation:v1`). Each aligned series carries a single coordinate frame (`frame`, `anchor_event_type`). `GET /api/experiments/{experiment_id}/treatments` paginates comparison groups (`planned`, `incomplete_planned_values`, `retired_unit`, `no_binding`, `reference_run`) over the experiment's home and current reference runs, pooling `planned` home runs with open bindings and exact decimal factor equality across blocks and replicate groups (out-of-cohort selections return `422 comparison_treatment_experiments`). See [Treatment lines](#treatment-lines) for pooled comparisons.

## Treatment lines

Set `group_by` to `treatment` to average runs in the treatments of one experiment. The
default, `run`, compares up to 12 runs on sparse series. Treatment mode reports
`alignment.interpolation = "linear_bracketed"` and carries a shared grid and one line
per treatment in each panel. The treatment fingerprint includes the grouping, experiment
ID, and experiment context revision. The “at t” cells use nearest observations without
interpolation.

A panel holds one metric, version, unit, method, basis, source kind, and coordinate frame.
Channels and assays use separate panels. Each line lists its contributing runs and the
reason for each excluded run. A run without the selected event has reason `no_anchor`.
A run with usable readings in more than one native series in the panel has reason
`multiple_series`.
A run without usable readings in the panel has reason `no_readings`.

For each member, use its full-resolution readings. Between neighboring readings, apply
[two-point Lagrange interpolation](https://dlmf.nist.gov/3.3.E14),
`(1 − s)y₀ + sy₁` with `s = (t − t₀) / (t₁ − t₀)`. A member contributes only within its
observed times. Different values at the same time make that time unavailable. An unavailable
or quality-excluded reading breaks interpolation on both sides. A censored assay result is
unavailable.

- **Channels.** A gap longer than four times the series' median positive interval breaks
  interpolation. Use the smallest grid step of 1, 2, 5, 10, 15, or 30 minutes or 1, 2, 3, 4,
  6, 12, or 24 hours that meets both bounds. The bounds are the largest member median
  interval and the span divided by `B − 1`, where `B` is `max_points_per_series`. For larger
  steps, round up to a whole number of days. The grid and span include zero in the panel's
  frame, and the grid uses the same step for negative times.
- **Assays.** Assays have no gap cap. Use the sorted union of member sample times when it
  fits in `B` points. For a larger union, use the regular grid.

At each grid time, `n` counts the available member values. The line reports their mean,
sample standard deviation with denominator `n − 1`, minimum, and maximum. Spread is null
for `n = 1`. The mean and spread are null for `n = 0`. See
[NIST measures of scale](https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm).

The default band is mean ± one sample standard deviation. The 95% confidence interval
is `mean ± t(0.975, n − 1) × sd / √n` for `n ≥ 2`. The server supplies the t quantiles keyed
by `n`. See
[NIST confidence limits for the mean](https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm).

Each `treatment_summaries` row identifies a treatment and panel. For each contributing run,
compute its last, minimum, maximum, and mean from the same full-resolution readings as
its run-mode summary. Summaries exclude `bad` readings even when the request includes
them in the lines. Aggregate each statistic across the runs with a value for that
statistic. Tied latest observations withhold a run's `last` value. Each cell
reports its own `n`, mean, sample standard deviation, minimum, and maximum, using the
same spread and t quantiles as the lines.

Treatment mode returns one `at_time_results` cell per requested column and treatment. It
aggregates the nearest eligible observations selected independently for each run, within
one hour for channels or four hours for assays. `excluded_runs` reports members with a
nearest-observation tie (`tie`), multiple series (`multiple_series`), a nearest observation
outside its tolerance (`out_of_tolerance`), or no usable observation (`no_value`). When the
remaining values differ in series kind, metric version, unit, method, or basis, the cell
withholds those values with `incompatible_series`. Each cell uses the same statistics and
t quantiles as the summaries.

Compare shades a band around each treatment mean in Grid and Overlay. The band breaks
where fewer than two runs contribute (`n < 2`). The band, tooltips and table cells use
one sample SD by default, with options for the 95% CI of the run mean or the range.
The legend gives each treatment's run count. The tooltip gives the count for that metric
and time. **Individual runs** draws the contributing runs as thin lines behind the bands
and means on the same time axis.

Treatment CSVs include the selected spread in their metadata and report all available
statistics. Series exports use elapsed or anchor-relative hours in the `time` column.
Summary exports use `time` for the requested hour of an “at t” cell and leave it blank
for other aggregations. A saved selection from a treatment comparison of up to 12 runs
records the individual runs and their sensor channels with the default per-run point budget.
Treatment grouping is a view setting.

Set `include_members` to `true` to return the reduced per-run `series` and `assay_series`
alongside the treatment lines. By default the response omits both member collections.
Member series reuse the readings already fetched for the comparison. Run mode always
returns its sparse series and ignores `include_members`.

Treatment mode accepts elapsed or event alignment. Absolute clock alignment returns
`422 comparison_treatment_alignment`. More than 48 runs or 12 treatments returns
`422 comparison_treatment_cap` with both limits. Runs outside a single experiment's home
and current references return `422 comparison_treatment_experiments`. A common home
experiment takes priority over experiments that contain the cohort only as references.

Treatment mode caps a request at 4,320,000 readings, the count from a measured
12-run comparison with one channel recording once per second for 100 hours per run.
Treatment mode counts stored channel points and independent assay rows for the selected runs and
metrics before loading any readings. The count includes readings before quality, eligibility,
and phase filters apply. Requested “at t” cells add their channel metrics and count their
separate assay reads. Over-limit requests return `422 comparison_treatment_readings` with
`max_readings`.

### Reference cases

- For assays on `exp(0.2t)` sampled every 4 h and 6 h, both members contribute at 4 h and 6 h.
  At 4 h, the mean is 2.3861 and SD is 0.2271. At 6 h, the mean is 3.4547 and SD is 0.1904.
- For values 4.1, 4.5, and 3.7, the mean is 4.1, SD is 0.4, and the range is 3.7 to 4.5.
  The 95% confidence interval is about 3.106 to 5.094.
- When a run ends at 96 h, values 4.0, 4.4, and 3.0 give mean 3.8 and SD 0.7211.
  At 120 h, values 5.0 and 5.4 give mean 5.2 and SD 0.2828. The 95% confidence interval
  at 120 h is about 2.659 to 7.741. A missing metric lowers `n` only in its own panel.
- Two runs with readings of 10 and 6, and 6 and 10, at 20 h and 40 h yield a mean
  per-run maximum of 10. The treatment mean line peaks at 8.

## Data revision and revision-addressed cache

`runs.data_revision` starts at `0` and increments once per committed command modifying scientific or plot inputs (see `GLOSSARY.md`). Metadata edits (rename, status change, deviation notes) leave `data_revision` unchanged.

Run data responses addressed by `(rev, catalog, release)` are immutable and cacheable by clients. The server verifies all three pins inside the read snapshot and refuses mismatches (`run_data_revision_mismatch` / `comparison_revision_mismatch`). When an origin exists, `runs.duration_hours` measures elapsed hours from `origin_ts_utc` to the latest timestamped reading of any quality. Without an origin, it uses the latest eligible `good` or `suspect` `time_hours` after point overrides (stored as `NULL` if negative).

## Interactive query budgets and admission

Typed scientific queries (`series`, `responses`, `table`) enforce whole-operation ceilings with no silent truncation and no implicit computation (`responses` and `table` read prepared matrices only):

| Limit | Value |
| --- | --- |
| Interactive request body / serialized payload | `64 KiB` / `5 MiB` |
| Series runs / metrics / discovered series | `12` / `8` / `48` |
| Points per series / total retained points | `4–2,000` (default `1,000`) / `48,000` |
| Capped eligible observations | `1,000,000` |
| Prepared home runs / references / responses / page | `500` / `12` / `12` / `50` (max `200`) |
| SQL statement / transaction / lock timeout | `5 s` / `10 s` / `250 ms` |

- Visibility resolves before counts or metric lookups so hidden runs/experiments always return generic `404`.
- Exceeding a budget returns `422` (or `413` for byte limits) with `scientific_query_refused` listing each limit, requested value, and allowance. `/estimate` computes bounded discovery counts (halting one past each ceiling) without extracting observations or taking a preparation slot.
- **Shared preparation admission** applies to interactive queries, response previews, template preparations, and demo comparisons and exports. The demo account shares a `60/min` limit across all visitors and allows `2` concurrent preparations per verified session. Other principals each have limits of `60/min` and `2` concurrent preparations. The server returns `429` if a request exceeds these limits or the workspace limits of `300/min` and `8` concurrent preparations. A slot that is never released expires after `30 s` for a query, `10 s` for a response preview, and `10 min` for artifact materialization. The server acquires and releases database-backed slots in short transactions outside the read snapshot.

## Growth window suggestion and run export

- **Growth suggestion (`GET /api/runs/{run_id}/growth-suggestion`):** read-only ephemeral estimate of an exponential biomass window and log-linear rate; stores no analysis run or receipt. When multiple biomass metrics qualify and `metric_id` is omitted, returns `metric_choice_required`.
- **Run export (`GET /api/runs/{run_id}/export`):** ZIP bundle (manifest format version 3, `scientific-dataset-v2`) containing requested time series, assays (with `censoring`), events, phases, sources, curations, and provenance pinned to `data_revision` and catalog fingerprint.
- **Run declarations:** runs can store workspace-scoped declarations for working volume, off-gas source, DO calibration, solutions, optical-density calibrations, and opening-zero species amounts; each change increments `runs.data_revision` and writes an audit row.
- **Off-gas reads:** run detail (`GET /api/runs/{run_id}`) and export `run.json` include `has_gas_source`. It is true whenever the run has a stored off-gas source declaration. A gas-series read (`GET /api/runs/{run_id}/gas-series`) for a run without a declaration returns `422 gas_source_missing`.

### Growth rate window

The search uses finite, positive readings of the selected qualities. With fewer than
three such readings it returns no window. For each start time, it takes the shortest
window with at least `min(5, n)` points, where `n` is the number of readings the search
uses, and whose log-linear fit doubles over the window. Readings at the same time
enter or leave together. [Hall et al. (2014)](https://doi.org/10.1093/molbev/mst187)
use at least five points to estimate growth rates.

The candidate qualifies if its R² is at least 0.95. The steepest qualifying window
wins, with slopes within a relative `1e-9` of the steepest resolved to the earliest start.
The suggested window sets `starts_at_first_reading` when it starts at or before the
first positive reading the search used, indicating possible lag in the window.

## Off-gas source

Declare the rig's composition, flow channels, and bases on the run with `PUT /api/runs/{run_id}/gas-source`. The gas-series endpoint and closures using [`from_run_declaration`](scientific-specifications.md#gas-form) read that same declaration. Correcting it increments the run's data revision and marks retained closure results from the earlier revision stale.
