# Run data contract

`GET /api/runs/{run_id}/data` returns the readings of one run for the charts on the run
detail page. This contract holds the rules of that response, the backend schema
`RunDataResponse`, the frontend schema `RunDataResponseSchema` and the run time-series
chart. It also holds the rules that other readers share with it: comparison
(`POST /api/runs/compare`), the run list summary, the growth suggestion and the run
export bundle. `run-comparison.md` holds the other rules of comparison.

## Response shape

A response holds one series for each acquisition, metric version and unit of the run.
Example: two pH probes in one vessel give two pH series.

- `variables` holds the series. Each series has its own `times` and `values`, of equal
  length. `times[i]` pairs with `values[i]`.
- `times` ascend.
- A series need not have a value at each `unified_time` entry. Instruments sample
  different metrics at different rates.
- `unified_time` is the sorted, unique union of the times that the series return. It
  holds each time of each series.
- Each series has its own point budget, so `unified_time` can hold more entries than
  `max_points`.
- `qualities` aligns with `times` and holds the quality of each returned point after the
  curations.
- The response leaves out a series with no plottable point after all filters. A run with
  no plottable series returns `variables: []`, `unified_time: []`, `downsampled: false`
  and `downsample_method: null`.
- `variables` follow the metric code, then the acquisition, metric version and unit
  (`backend/app/services/series_queries.py`).

The chart pairs `variable.times[i]` with `variable.values[i]`, never with
`unified_time[i]` (`frontend/src/components/charts/run-time-series-options.ts`).

## Request parameters

| Parameter | Form | Default |
| --- | --- | --- |
| `series_representation` | `acquisition-v1`; required | none |
| `max_points` | integer from 10 to 10000, the point budget of each series | 1000 |
| `quality` | comma-separated quality values | `good,suspect` |
| `metrics` | one exact public metric code; repeat the key for more | every metric |
| `start_hours`, `end_hours` | finite elapsed hours | no bound |
| `rev` | the data revision that the client expects | none |
| `catalog` | the catalog fingerprint that the client expects | none |

- A missing or unknown `series_representation` returns `422`. The response echoes the
  value.
- fermPlot trims each `metrics` entry. A blank entry returns `422 invalid_metric_filter`,
  also beside other entries.
- A metric code matches exactly, with case. fermPlot keeps the first of two equal
  entries.
- An unknown metric code matches no series and is not an error. The known codes still
  return their series.
- The order of the `metrics` entries does not change the order of `variables`.
- A bound that is not a number returns a validation `422`. NaN or an infinity returns
  `422 invalid_hour_window`.
- The bounds include their ends: `start_hours <= time_hours <= end_hours`. Equal bounds
  are valid. `start_hours > end_hours` returns `422 invalid_hour_window`.
- The metric, quality and hour filters apply before the counts and the reduction.

## Quality selection

A default read shows the readings that a scientist can trust or has doubts about. It
hides the readings that a scientist marked `bad`.

- With no quality set, run data and comparison apply `DEFAULT_QUALITY_FILTER`, which is
  `("good", "suspect")` (`backend/app/core/quality.py`). Scientific series queries
  (`scientific_queries.py`) apply the same default.
- A quality set that holds `bad` asks for the diagnostic read. Nothing else changes with
  it.
- Run data refuses an empty set with `422 invalid_quality_filter`. Comparison refuses it
  with a request validation `422`. Neither falls back to the default.
- `quality_filter` in the response is the applied set in the order `good`, `suspect`,
  `bad`. The schema refuses an empty set and a returned point outside it.
- `quality_filter` depends on the request and on the deployed default, never on the
  run. A release that widens the default must therefore drop the cached responses.
- The run detail page labels a diagnostic read and offers the control that asks for
  one. It drives one selection into the panel chart, the hover card and the table.
- Each plotting surface shows a `suspect` point apart from a `good` one, or leaves it
  out. `frontend/src/components/charts/flagged-markers.ts` gives one marker set to all
  surfaces.
- The markers are a hollow circle for `suspect` and a hollow diamond for `bad`. A
  censored assay result at its bound has a hollow triangle: down for `left`, up for
  `right`.
- `frontend/src/lib/quality.ts` holds the one client copy of the default set. The
  analysis controls and the diagnostic query value read it.

`read_channel_series` (`backend/app/services/channel_series.py`) applies the quality
selection before `decimate_series` (`backend/app/services/channel_decimation.py`)
receives the points. Thus `original_point_count`, the end points, the buckets, the
extrema, `median_interval_hours` and the cadence gaps count only selected points. A `bad`
outlier cannot win a bucket. An unavailable observation breaks the line whatever its
quality ("Unavailable observations").

`quality_exclusions` holds one positive count for each run, series and quality that the
selection left out. The count covers the eligible points inside the metric, hour,
phase and workspace filters, also points with no number. The reduction does not change
it. A series with no selected point still has its count. A request for every quality
gets no exclusions.

On the run list, the headline values and the sparklines use the default set. The stored
duration uses it only for a run without a time origin ("Run duration"). The quality counts of the run list include every quality. The diagnostic
control of comparison asks for every quality in a separate fetch and shows a warning.
Both plot surfaces show the excluded counts of each series.

## Reduction

A chart needs a limited number of points. The server keeps the first and last points
and the extremes of each bucket. Thus a single drop in dissolved oxygen stays visible.

The reduction works on each series of each run separately. It returns only stored
points. It never interpolates, averages or resamples. It leaves out the points with no
number before it counts.

The reader orders the points of a series by `time_hours`, then by data source, source
row and source column. Two points at one time stay two points. Let `N` be the number of
points and `M` the point budget:

1. If `N <= M`, the reduction returns all `N` points.
2. Otherwise it keeps the points at positions `0` and `N - 1`. Let `B = floor((M - 2) / 2)`
   and `L = N - 2`.
3. Bucket `b`, for `0 <= b < B`, holds the interior positions from `floor(b * L / B)`
   up to `floor((b + 1) * L / B)`, without the last. It keeps the lowest and highest
   value of the bucket.
4. Of equal lowest or equal highest values, it keeps the earliest point in series order.
5. It returns each kept point once, in series order.

When `N > M` and `M` is odd, the reduction returns at most `M - 1` points. Equal-count buckets such as `ntile()` give
other boundaries and must not replace this arithmetic.

`original_point_count` is `N`. A series has `downsampled` true when `N > M`. The
response has `downsampled` true when one of its series has. `downsample_method` is
`"minmax"` exactly when the response has `downsampled` true, else `null`. The schema
refuses flags that disagree with the counts.

`decimate_series` is the one production reduction for run data, comparison and the run
list sparkline. `backend/tests/downsample_reference.py` (`downsample_series`) is an
independent reference for it, and no production code calls it.

`decimate_series` treats an infinite value as a plottable extremum. The database
refuses an infinite value or time in a channel row (`chk_measurement_channels_value_not_infinite`,
`chk_measurement_channels_time_hours`). `backend/tests/test_downsample.py` therefore
checks the infinity case against the algorithm alone.

[`fixtures/run-data-bounded-selection.json`](fixtures/run-data-bounded-selection.json)
holds the inputs and expected point IDs of these rules. A test stores the rows in ID
order, so the ID order and the source row order agree. Conformance tests read its rows
and expected IDs directly. A separate expected-ID table in a test is not allowed.

## Cadence and gaps

The cadence is the usual time between two readings of a series. A gap is a stretch with
no reading that is much longer than the cadence. The chart breaks its line at a gap.

- The reader calculates the cadence and the cadence gaps from the selected plottable
  points before the reduction. The reduction therefore cannot hide a gap.
- An eligible reading with no number (`source_unavailable`) also breaks the line. This
  break does not depend on the cadence or on the quality selection.
- `median_interval_hours` is the median of the intervals greater than zero between
  consecutive points. Two points at one time add no interval. It is null with fewer than
  two points or no such interval.
- The median interpolates as PostgreSQL's `percentile_cont` does, so an interval at the
  threshold stays on the same side.
- `gap_after[i]` is true when a stored interval between kept point `i` and kept point
  `i + 1` is greater than four times `median_interval_hours`.
- `gap_after[i]` is also true when an unavailable observation of the series lies between
  kept points `i` and `i + 1`.
- `gap_after` is false at the last kept point.
- `gap_reasons` aligns with `times` and is null exactly where `gap_after` is false. Its
  values are `cadence` and `source_unavailable`. When both apply, the reason is
  `source_unavailable`.
- `terminal_gap_reason` is `source_unavailable` when an unavailable observation follows
  the last kept point, else null.
- `RunComparisonSeries` carries `median_interval_hours` and `gap_after`, without the
  reasons.

The reduction keeps no point because it lies beside a gap. A series with bursts of
readings therefore cannot grow its own response. Under reduction the break lies within
one bucket of the stored gap. A request with no reduction gives its exact ends.

The chart keeps `connectNulls: false`. After a point with `gap_after` true it adds a
null point and shades the interval to the next point with the muted chart token
(`frontend/src/lib/chart-rules.ts`). An irregular series whose intervals stay at or
under four times the median has no cadence break.

The hover card never interpolates (`frontend/src/lib/temporal-nearest.ts`):

- The base tolerance of a series is half `median_interval_hours`. For a reduced series it
  is the greater of that and half the width of one bucket.
- The card finds the nearest observation with a linear scan of the sorted points. Each
  panel row applies its own tolerance.
- Outside the tolerance a row names the time of the nearest observation, shows no value
  and shows no quality marker.
- If every adjacent interval of the nearest observation exceeds the base tolerance, the
  tolerance is half the smaller adjacent interval. This also applies at the first and
  last observation, which have one adjacent interval.
- Thus a sparse tail of assays after dense ones still shows its values. A long outage
  does not make an old observation look current.

## Unavailable observations

A source can report an observation without a usable value: an empty cell, the text
"NaN", an infinity, or text that is not a number. The value condition records which.

- The raw and normalized rows carry `value_condition`. Only a `finite` row has a
  `value_numeric`, and the database refuses another pairing
  (`chk_<table>_value_condition_numeric`).
- The curated `measurements` row carries the `value_condition` of its normalized row. An
  unavailable observation holds PostgreSQL NaN in `value_numeric`.
- The database refuses a curated `finite` row without a finite number, and a row of
  another condition with one (`chk_measurements_value_condition`,
  `chk_measurements_value_condition_numeric`).
- A channel row holds the value condition of each point. It leaves the list empty when
  each point is `finite`.
- The channel reader marks a point unavailable from the value condition of its channel
  row. An unavailable point is not plottable.
- An unavailable observation inside the requested hours breaks the line, whatever its
  quality. One outside the requested hours changes nothing.
- Example: the read asks for `quality=suspect`, and a `good` unavailable observation lies
  between two `suspect` points. The response breaks the line there.
- The counts of a series include only points of the selected qualities.
- The CSV reader refuses a token that is not finite and drops an empty cell. Thus a CSV
  upload gives only `finite` readings.
- Another reader of files emits an unavailable value with `value_numeric` null, the token
  in `value_raw` and the condition in `value_condition`.

A numeric method that would cross a break declares how it treats it. It refuses to
cross, or it evaluates each part apart and reports their coverage. A method that only
aggregates valid observations counts the unavailable observations that it left out.

## Time origin

The response carries `origin_ts_utc` and `origin_kind`, the time origin of the run, from
the same row whose `data_revision` addresses the response. The database check on
`runs` keeps both null or both present.

- Curves use the stored `time_hours`.
- The frontend places absolute run events, phase bounds and samples with only a
  timestamp at their elapsed hours from `origin_ts_utc`. It never uses `run_start_ts_utc`
  of another response.
- A relative phase or sample already carries elapsed hours from the same origin.
- With no time origin, the frontend draws no absolute marker or band and offers no
  absolute clock.
- `RunSummary` carries the same two fields. Comparison places the event bands of each
  run from that run's own time origin, and draws none for a run without one.

`source-interpretation.md` holds the rules for how fermPlot sets the time origin.

## Warnings

`warnings` is always present and holds at most one entry for each code. A run with no
warning returns an empty list.

| Code | Meaning | `count` | `detail` |
| --- | --- | --- | --- |
| `duplicate_timestamp` | Two or more readings of one metric have the same elapsed time | rows that validation flagged | at most 20 groups: `metric`, `time_hours`, `row_indexes`, `acquisition_id`, `columns` |
| `unit_unresolved` | A column whose unit fermPlot cannot use | rows of those columns | one entry for each column: `column_name`, `unit_symbol`, `row_count`, `reason` |
| `unit_mismatch` | One metric returned in two or more stored units | points of those series before reduction | `metric` and its `units` |

- `source-interpretation.md` refuses a timestamped file that repeats an instant for one
  metric. Thus the duplicates come from a `Time (h)` column that repeats a time.
- Validation flags each repeated reading `duplicate_timestamp` and gives it quality
  `suspect`. The quality selection and the reduction treat each one as its own point.
  The response returns those that remain in series order. The warning counts them all.
- `unit_unresolved` covers a unit symbol that matches no unit (`unresolved`). It also
  covers a unit of another dimension than the metric (`incompatible`).
- Ingestion never curates the readings of such a column, so the plot cannot show them.
  The warning tells the scientist that they exist.
- The first two codes come from the step summaries of the newest completed ingestion
  job of each source. A reading without such a job adds nothing.
- Thus their cost does not grow with the number of readings. The filters and the
  reduction of the request do not change them.
- `unit_mismatch` depends on the request. The response returns each stored unit as its
  own series and converts no value.

## Acquisition series

A series is one acquisition with one metric and metric version, effective unit, method,
basis, native origin and coordinate view. The descriptor carries the stable `metric_id`
and the recorded `metric_version`.

- `descriptor` carries those values and the catalog fingerprint.
- `series_id` is `acquisition-v1:` and the SHA-256 of the canonical JSON of the
  descriptor. It leaves out the instrument, channel and technical replicate labels.
- Each series names its acquisition. `observation_origins` aligns with `times`. Each
  origin names the source, row and column of the cell in the uploaded file.
- A generated row ID is never the only identity of an observation.
- Equal times in two acquisitions stay in two series. Reduction, cadence, gaps and
  quality exclusions use the whole series identity.
- A channel row always names its acquisition and metric. Thus run data and comparison
  report no `acquisition_unresolved` or `metric_identity_unresolved` exclusion.
- For the same reason they report no `metadata_incomplete`, `legacy_metric_identity` or
  `missing_relative_time` warning.
- A point whose unit evidence does not admit it counts in `eligibility_exclusions`. The
  reader withholds it before the quality selection and the reduction.
- Eligibility uses the unit evidence that the generation recorded
  (`scientific-unit-evidence.md`). A current catalog default cannot make older evidence
  valid.
- A missing number and the quality are two separate decisions.
- A run list headline or sparkline uses exactly one eligible series. With zero or
  several, it shows no value, the series count and the reason.
- The reasons are `no_eligible_series` and `multiple_series`. fermPlot never averages
  two instruments or two technical replicates. One eligible series with no usable
  number gives `no_numeric_measurements`.
- A reading that has no channel row adds nothing to the quality counts of the run list
  or to `excluded_observation_count`.

## Assay results in the response

The response carries the samples, the assay results, the events and the phases of the
run in the same snapshot as the readings (`backend/app/services/run_companions.py`).

- The assay results follow the same metric, hour and quality selection. The hour filter
  uses the sample time.
- An assay result that a reading also gives is a projection. Examples: it names the
  reading, or it has a source-cell origin in a time-series acquisition.
- A projection is not an independent observation. The response leaves it out and counts
  it in `assay_projection_count`.
- The eligibility check comes before the quality selection. Each has its own field:
  `assay_eligibility_exclusions` and `assay_quality_exclusions`.
- A censored result such as "less than 0.1 g/L" is ineligible as `result_censored`
  (`metric-identity.md`). Another unit or acquisition reason takes precedence.
- The response returns a censored result on `assay_censored_results`, with its
  descriptor and `censoring`, when `result_censored` is its only reason and the request
  selects its quality. `assay_censored_total` counts them. Each one still counts under
  `result_censored` in `assay_eligibility_exclusions`.
- `assay_results` and `assay_result_total` never hold a censored result. Thus no reader
  of the eligible results takes a bound for a number.
- The run panels and the overlay draw a censored result at its bound with the censored
  marker.
- The response holds at most 5,000 samples, 5,000 eligible assay results and 5,000
  censored ones, in UUID order.
- `sample_total`, `assay_result_total` and `assay_censored_total` give the exact counts,
  so a cut list is visible.
- The response holds every event, ordered by UTC timestamp with nulls first, then by
  creation time and ID. It holds every phase, ordered by creation time and ID.
- A direct read of assay results keeps the projection mark, so a caller can see it.
- The client keeps or replaces the whole response at once, also when the revision or the
  selection changes. Chart exports use the shown response and load nothing again.

## Channel read boundary

Ingestion writes one row for each reading in `measurements_raw`,
`measurements_normalized` and `measurements`. It also writes the channel rows in
`measurement_channels` (`docs/adr/0004-channel-rows.md`). Plots, exports and response
jobs read only the channel rows.

Curations are rows in `measurement_point_overrides`. The reader applies them each time
it reads a channel (`measurement-rw.md`, "Point overrides").

One reader serves run detail, comparison, scientific series queries, the run list
summary and the growth suggestion: `read_channel_series`
(`backend/app/services/channel_series.py`). It reads through `fetch_stored_channels`
(`backend/app/services/channel_fetch.py`).

1. One statement fetches the channel rows of the selection. It sends the point lists in
   PostgreSQL's binary array form.
2. The statement keeps only rows of the active workspace and the selected runs, metrics
   and acquisitions. It leaves out a row wholly outside the requested hours.
3. A channel with `time_source = 'projected'` stores no instants. The reader gives each point the
   time origin plus its elapsed hours (`source-interpretation.md`).
4. The reader applies the point overrides of the applied curation actions. For each field
   the latest action wins.
5. It then applies the hour window, the phase, the eligibility, the quality selection,
   the counts and the reduction to the lists.

No reader of points reads the row tables, and no fallback to them exists. A failed
channel read fails the request.

Comparison selects the kept points in series order, on the run's own clock, before event
alignment. It aligns only the kept points, and then orders them by aligned time.
Comparison applies its phase filter before the selection. Comparison reports each series with no remaining point as a `missing_series` entry
with its descriptor and the reason. It does so also when another acquisition of the
metric plots. A requested or found pair of run and metric with no series at all gets an entry with a
null descriptor.

## Run list readers

- `GET /api/runs/summary` (`backend/app/services/run_summaries.py`) reads its metric
  columns and its sparklines through the channel reader, in one read for the page.
- The sparkline keeps at most 40 points (`SPARKLINE_MAX_POINTS`) through
  `decimate_series`.
- `mean` is the exactly rounded sum of the usable values (`math.fsum`) divided by their
  count.
- The quality counts are the stored points of the run by quality after the point
  overrides. One statement counts the quality list of each channel.
- The reader fetches and counts point by point only a channel with an applied quality
  override.
- The `flagged` filter keeps a run with a channel point that is `suspect` or `bad` after
  the overrides (`backend/app/services/flagged_channel_points.py`).
- That filter is one SQL condition and fetches no point list. A channel qualifies when
  an applied override flags a point and no later applied override sets that point's
  quality.
- A channel also qualifies when it stores more flagged points than it has points with an
  applied quality override among them.
- A run has a curated generation when it holds a channel row or an assay result
  (`has_curated_generation`). The run read shows it, and the status moves check it
  (`state-machine-inventory.md`, "Run status").

## Stored run duration

Each run stores one `duration_hours`, counted from 0 h. `refresh_run_temporal_boundaries`
(`backend/app/services/run_temporal_boundaries.py`) writes it.

- A run with a time origin stores the hours from `origin_ts_utc` to its latest instant.
  Stored and projected instants count, of every quality. The value is null without an
  instant.
- A run without a time origin stores its largest `time_hours` of a `good` or `suspect`
  point after the point overrides. The value is null without such a point.
- fermPlot stores a negative value as null.
- Example: a run without a time origin has points at 20 h (`good`) and 60 h (`bad`). It
  stores 20 h. After a person declares a time origin, it stores 60 h.
- The function writes the value each time it restates the boundaries. A curation, also a
  reversal, refreshes it for each run whose points changed.
- `GET /api/runs`, its `sort=duration_hours`, the run summaries of comparison, the run
  detail response and `run.json` of the export bundle read the stored value. No reader
  calculates its own.

## Data revision

The data revision tells a client whether the data of a run that a plot or a comparison
uses has changed. `GLOSSARY.md` lists the changes that increase it.

- `runs.data_revision` is a non-null PostgreSQL `BIGINT` with default 0. The check
  `chk_runs_data_revision_nonnegative` refuses a negative value.
- A new run starts at 0. The first saved change to its plotted data makes it 1.
- `bump_run_data_revisions` (`backend/app/services/run_data_revisions.py`) increases it
  by one with an atomic database addition. It returns the new values in UUID order.
- The counter never decreases and nothing resets it on a run that exists. An increase
  past the `BIGINT` maximum fails the whole change.
- The JSON and query form is a decimal string that matches `^(0|[1-9][0-9]{0,18})$`,
  with a value of at most `9223372036854775807`.
- A JSON number, a sign, a leading zero, an exponent, a fraction or a value out of range
  is invalid. A client keeps the string, and JavaScript never converts it to `number`.

The counter covers the stored inputs of a run plot or a comparison:

- curated values, qualities and metrics;
- samples and assay results;
- run events and phases;
- the stored time boundaries that plots and comparisons align on.

It does not cover the name, the description, the status or the archive fields of the
run. It also does not cover these:

- job state;
- raw or normalized rows without a curated change;
- a mapping change without a reprocess;
- deviation notes, audit trail entries or curation records alone;
- analysis results;
- the global catalogs of metrics, units, roles and settings;
- the deletion of the run.

`workspace-writer-inventory.md`, "Run data revisions", names the code that increases the
counter in each flow. Lower-level services and bulk writers never increase it.

- One saved change increases the counter once for each run whose data changed. The count
  of observations, files or batches does not matter.
- A remap with its reprocess is one change and increases it once.
- The increase happens in the same transaction as the data change. A rollback or a
  failure leaves the earlier value.
- A request that changes no plotted data leaves the counter. Examples: an equal value, a
  retry of finished work, a dry run.
- A change with an audit trail entry writes that entry after the data and before the
  increase. A failed strict audit write rolls back the data and the increase.
- When the non-strict audit policy drops an entry inside its savepoint, the increase
  still happens if the data change commits.
- A change to one metric invalidates all chart data of the run.
- The counter does not cover the catalog. A cache that depends on the catalog also keys
  on the catalog fingerprint.

The run summary, detail and data responses expose `data_revision` from the run row that
the request already reads. A change response gives the value that the increase returned,
never a value read again after the commit. A change to several runs returns
`(run_id, data_revision)` pairs in UUID order. No response claims a new revision for a
change that changed nothing.

## Revision-addressed cache

A client can cache a run data response for a year, because the response at one address
never changes. The address names the data revision and the catalog fingerprint.

- A request can carry `rev` and `catalog`. The server compares both with the current
  values inside the snapshot, before it selects any point.
- A `catalog` that is not a SHA-256 digest returns a validation `422`. A digest that is
  not current returns `409 run_data_revision_mismatch` with `current_data_revision` and
  `current_catalog_fingerprint`.
- A `rev` in the wrong form returns `422 invalid_data_revision`.
- A valid `rev` that is not current returns the same `409`. The server never returns
  current points under an old address.
- The address is the run ID, `rev`, `catalog`, `series_representation` and every
  selection parameter.
- A successful response with both `rev` and `catalog` answers
  `Cache-Control: private, max-age=31536000, immutable`. A successful response without
  either answers `private, no-store`. So do the `409` and `invalid_data_revision`.
- Those responses vary on `Authorization`, `Cookie` and `X-Workspace-ID`. No shared
  proxy may cache them.

`catalog` is the SHA-256 of the metric and unit rows of the catalog, in ID order with
sorted keys (`scientific_catalog_fingerprint`). It covers the identity, labels and
symbols of the catalog, the canonical units and the conversions.

Each field of the response has one owner. The owner is the identity whose change makes
the field change.

| Response fields | Owner |
| --- | --- |
| `run_id` | the address |
| `data_revision`, time origin, samples, events, phases, assay results, the warnings of completed generations | data revision |
| the `unit_mismatch` warning | data revision, catalog fingerprint and selection together |
| `metric_definitions`, catalog labels, symbols, metric identity, canonical units | catalog fingerprint, with the stored inputs of the run |
| time lists, series, reduction fields | data revision, catalog fingerprint and selection |
| `quality_filter`, `series_representation` | selection |

- A field without an owner does not belong in the response.
- The run name, description, status and run metadata are not fields of `RunDataResponse`.
  The `ingestion_incomplete` mark is one of them.
- These fields come from the run detail record, which the client checks again. Thus a
  rename cannot stay hidden behind a cached address for a year.
- `run-data-field-ownership.json` lists every object and field of the response with its
  owner. A test in `backend/tests/test_runs_api.py` requires each one there.
- Free-form metadata inside samples, assay results and phases belongs to those records,
  never to the run.

The frontend (`frontend/src/features/runs/lib/run-data-query.ts`, `runDataQueryKey`):

- The cache key holds the workspace scope, the run and `rev`. It also holds the series
  representation, `catalog`, the metric codes, the quality, the hour bounds and the point budget.
- A diagnostic read therefore never reads or writes the entry of a default read.
- A change sets the revision that its own transaction returned before it invalidates
  older keys.
- Tabs of one origin broadcast each newer revision on `fermplot.run-data-revisions.v1`.
- Focus and reconnect read the small run detail record again, so a change from another
  writer reaches each tab.
- A read of a new window keeps the last chart visible, waits for zooming to stop and
  aborts the requests that a newer one replaces.

`GET /api/runs/{run_id}` answers `private, no-cache` with an ETag. The ETag hashes the
representation, the run ID, `data_revision`, `updated_at` and the catalog fingerprint.
A request whose `If-None-Match` equals it answers `304` with no body.

The frontend keys the run record by principal, workspace and run ID, and sends the
cached ETag on each read. A record with an older `data_revision` than the cached one
does not replace it.

## Scientific snapshot

Run data, comparison and the growth suggestion read in their own transaction
(`get_scientific_db`, `backend/app/db/database.py`).

- The transaction is `REPEATABLE READ, READ ONLY`, set before its first statement and
  separate from the session of authentication.
- One snapshot gives the revisions, the points, the warnings and the alignment inputs. A
  writer that commits meanwhile cannot change the response.
- For run data and comparison, the dependency closes the transaction after it builds the
  response and before it sends it. The growth suggestion keeps its transaction until
  the request ends.
- A revision that the snapshot does not hold returns the `409` above. Otherwise the
  whole snapshot is valid.
- Each statement may take 5 seconds and each lock wait 250 milliseconds. The whole
  transaction may take 10 seconds.
- The server checks the deadline before each statement and before the commit. It does
  not interrupt Python work, the wait for a connection, a network failure or a rollback.
- A spent budget or a lock timeout closes the snapshot. The response is
  `503 scientific_read_unavailable` with `Retry-After: 1` and `private, no-store`.
- No partial response leaves the server. The server removes the transaction settings
  and listeners before the connection serves another request.

`backend/tests/test_run_data_snapshot_race.py` commits a writer between the revision
read and the point read. It covers run data, and comparison with one or two changed
runs. The run data case must pass and carries no expected-failure mark.

## Comparison pins

A comparison request can name the revisions and the catalog that the client expects.

- `expected_revisions` holds `run_id` and `expected_data_revision` for each run, in the
  order of `run_ids`. The schema refuses another order.
- `expected_catalog_fingerprint` names the catalog.
- The server checks both before it selects any point. A difference returns
  `409 comparison_revision_mismatch` with `current_revisions` and
  `current_catalog_fingerprint`.
- A request without pins gets one current snapshot. The interactive comparison always
  pins both.
- The response holds the request, `input_revisions`, `catalog_fingerprint` and
  `fingerprint`.
- `fingerprint` is the SHA-256 of the representation `scientific-dataset-v2`, the series
  representation, the request without its pins, the input revisions and the catalog
  fingerprint.
- The client marks a shown comparison stale when a tab broadcasts a new revision of one
  of its runs. It checks again on focus and reconnect.
- The client drops the response of a replaced request, even when the abort fails.
- An export records the shown revisions and fingerprint
  (`frontend/src/features/comparison/lib/comparison-provenance.ts`).

## Run export bundle

`GET /api/runs/{run_id}/export` returns a ZIP file with the data of one run
(`backend/app/services/run_export.py`). `include` selects its parts.

- The manifest records format version 2 and the dataset protocol `scientific-dataset-v2`.
  It also records the series representation, the data revision and the catalog
  fingerprint.
- The manifest records the selection: every quality, full resolution, the frame relative
  to the run, and ineligible values withheld.
- `run.json` is the `RunDetail` that the run detail route returns, from the same
  function (`run_detail_read`). Thus it carries `origin_ts_utc` and `origin_kind`.
- `timeseries.csv` and `metric_versions` in the manifest read the channel rows with the
  point overrides applied. They read no row table.
- Each `timeseries.csv` row is one stored point, eligible or not, with its ineligibility
  reason from the evidence and reviews of its channel.
- An unavailable point keeps its row, its quality and a NaN value. An ineligible point
  has a blank value.
- The rows follow the metric code, the acquisition, the time, the data source, the
  source row and the column.
- `timeseries.csv` holds no `acquisition_unresolved` or `metric_identity_unresolved` row.
  `metric_versions` holds no null metric code.
- Each row of `timeseries.csv` and `assays.csv` carries the series descriptor, the
  acquisition ID, the observation origin and any ineligibility reason.
- An assay row keeps its reported value and unit, and `censoring` (`left`, `right` or
  empty). The manifest counts the projections, and `assays.csv` never repeats one.

The server builds the whole ZIP in a new snapshot, into a private temporary file that
only its owner can read.

- The limits are 64 MiB of uncompressed parts in total, 64 MiB of ZIP file and 10
  seconds. The 5-second statement and 250-millisecond lock limits also apply.
- The server fetches channel rows one metric at a time. It fetches the other rows in
  batches of 1,000 and starts each batch after the sort key of the last row (keyset). It copies source files in chunks of 64 KiB and checks the deadline between them.
- A file over the limit returns `413 run_export_too_large`. A spent deadline returns
  `503 scientific_read_unavailable`.
- The ZIP body starts only after the build and the snapshot finish.
- Delivery answers `private, no-store` and holds no transaction. The server deletes the
  file after delivery, after a failure and after a disconnect.
- A copied source file with a stored SHA-256 must match it. A difference returns
  `503 source_checksum_mismatch`.
- A source without a stored checksum carries `unverified_source`. A stored path alone
  does not prove the content.

## Marker groups and series colors

A person can enter several assay results for one analyte by hand, for example glucose
by HPLC and by a YSI analyzer. The chart draws them as one marker group.

- Manual entries form one group when they agree on metric, version, unit, basis,
  catalog fingerprint and coordinate frame (`assayPlotKey`, `frontend/src/lib/series-identity.ts`).
- The group has one panel and one legend entry. Entries with different methods share it.
- Each entry stays its own acquisition and series. Each point keeps its acquisition ID,
  observation origin, sample name and method.
- The hover card and the overlay tooltip name the sample and the method.
- The group draws each point. It reduces or joins nothing across entries. Entries with
  no shared coordinate frame stay in separate groups.

Chips, panels, the panel export and the overlay take their colors from one assignment,
`seriesColorSlots`. Each plotted series takes its position in the panel order of the
run. A chip takes the color of the first series of its metric. The overlay legend lists
each plotted series or marker group.

## Analysis runs

`GET /api/analysis-runs` and `GET /api/analysis-runs/{id}` return a stored analysis run
with every result that it stored, whatever its method version or result types. Each
analysis run returns the quality selection that it used in `quality_filter`.

## Growth rate window

`GET /api/runs/{run_id}/growth-suggestion` suggests one exponential growth window on a
run and the growth rate over it. The run Analysis tab shows it as a suggestion.

- The server calculates the suggestion on each read and stores nothing: no analysis run,
  no result, no job, no receipt.
- The data revision of the run does not change. The route needs no capability and no
  pilot catalog plan.

**The search** (`backend/app/services/growth_window.py`). The search reads the finite,
positive observations in time order.

- For each start observation, the candidate is the shortest run of at least `min(5, n)`
  consecutive observations whose fitted log-linear change reaches a doubling.
- The condition is `slope * (t_end - t_start) >= ln 2`. A candidate qualifies with R² of
  at least 0.95.
- The search selects the qualifying candidate with the largest slope. Among slopes
  within a relative 1e-9 of it, it selects the earliest.
- There is no minimum rate and no fallback. With no qualifying candidate, or fewer than
  three positive observations, there is no window and no number.

**The number.** The rate is `rate:v1` with `fit=log_linear` (`scientific-specifications.md`)
over the chosen window as one closed interval.

- The evaluator (`scientific_methods.evaluate`) calculates it. The search only chooses
  the interval, and no other fit reaches the response.
- `rate` carries the `outcome` and `reason` of the evaluator unchanged, with `value`,
  `r_squared`, `n` and `standard_error`.
- The unit is `1/h`, and `doubling_time_hours` is `ln 2 / value`. Values stay in the unit
  of the series.
- The evaluator receives every point of the series with its quality. `accounting` counts
  points of another quality as `quality_excluded`.
- It counts selected points outside the window as `outside_window`.
- `search_nonpositive_excluded` counts the selected finite observations that the search
  skipped because they are not positive.

**Which series.** The route selects the series by metric identity
(`metric-identity.md`, "Quantity kind and species"), never by `analysis_role`.

- Without `metric_id`, the candidates are the active metrics with
  `quantity_kind = concentration` and `species` `biomass` or `viable_cells` that hold a
  number on the run.
- The route uses one candidate. `metric_id` names any other metric with a number on the
  run. It is the only way to a metric without a class, such as `od_600`.
- The points come from the channel reader, after the point overrides, and only eligible
  points count. The route reads the candidate metrics once, at every quality and with
  no reduction. It then applies `quality` to the search and to the evaluation.
- The reader gives one series for each acquisition, metric version and unit. The
  suggestion never joins two series and takes no acquisition parameter.

**Quality.** `quality` is `good` (the default) or `good,suspect`. It selects the points
that the search reads and the points that the evaluator includes.

**Outcomes.** A visible run always answers `200` with one `outcome`:

| `outcome` | Meaning | Carries |
| --- | --- | --- |
| `suggested` | A window was found | `metric`, `acquisition`, `unit`, `window`, `rate`, `accounting` |
| `no_window` | The series has no qualifying window | `metric` and, when one series holds a selected number, `acquisition` and `unit` |
| `no_biomass_metric` | No candidate metric holds a number on the run | nothing |
| `metric_choice_required` | Several candidate metrics hold a number | `candidates`, one per metric |
| `series_choice_required` | Several series of the metric hold a selected number | `metric` and `candidates`, one per series with its `acquisition` and `unit` |

`rate.value` is null when the evaluator returns no value over the window. `rate.outcome`
and `rate.reason` say why.

**Refusals.**

- A run that the caller cannot see is the generic `404 not_found`.
- A `metric_id` that names no metric, or a metric with no number on the run, is
  `404 metric_not_found`.
- Another `quality`, also `bad`, and a `metric_id` in the wrong form are
  `422 invalid_growth_suggestion_request`.
- The route refuses delegated credentials (`backend/app/core/delegated_inventory.py`).

The response also carries `run_id`, the `data_revision` of the run, the `quality` used
and the `evaluator_version`.

`make analysis-scoring` scores the rule against the generator truth
(`docs/analysis-scoring.md`). The first holdout measurement is
`docs/evidence/2026-11-15-analysis-scoring-holdout.md`.

## Value-fidelity oracle

[`fixtures/value-fidelity/`](fixtures/value-fidelity/) holds the expected values of
each CSV cell through raw, normalized and curated storage to the run data and comparison
responses.

- `generate_expected.py` writes `expected.json`. It runs the real upload and ingestion
  against a test database that the caller names.
- A commit that changes `expected.json` names, in its message, the contract section that
  requires the new values.

## Enforcement

| Surface | Where | What it enforces |
| --- | --- | --- |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | equal lengths, ascending `times`, sorted unique `unified_time` that holds each series time, counts and flags that agree, `gap_reasons` exactly where `gap_after`, a non-empty `quality_filter` that holds each returned quality |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`get_run_data`, `compare_runs`, `get_run`) | parameter checks, the default quality set, revision and catalog checks, cache headers |
| Series reader | `backend/app/services/channel_series.py` (`read_channel_series`) | channel rows only, overrides, eligibility and quality before counts and reduction |
| Reduction | `backend/app/services/channel_decimation.py` (`decimate_series`) | the reduction, the cadence and the breaks |
| Reference | `backend/tests/downsample_reference.py` (`downsample_series`) | an independent copy of the reduction for tests |
| Frontend validation | `frontend/src/lib/validation/runs.schema.ts` | equal lengths, ascending `times`, the `unified_time` union and `gap_reasons` where present; requires `qualities` and a non-empty `quality_filter`; accepts `original_point_count`, `downsampled`, `downsample_method`, `gap_reasons` and `terminal_gap_reason` as optional; only the backend checks that counts and flags agree and that each returned quality is in `quality_filter` |
| Frontend parameters | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataParams`) | the parameters of the route |
| Chart | `frontend/src/components/charts/run-time-series-options.ts` | pairs `times[i]` with `values[i]` |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | a notice with returned and original counts exactly when `downsampled`; the diagnostic label |

```bash
cd backend && uv run pytest tests/test_runs_api.py tests/test_downsample.py \
  tests/test_run_data_quality_defaults.py tests/test_retained_measurements_property.py \
  tests/test_unavailable_observations.py tests/test_run_data_snapshot_race.py
cd frontend && bun run test:run src/lib/validation/__tests__/runs.schema.test.ts
```
