# Run data contract

`GET /api/runs/{run_id}/data` returns the readings of one run for the charts on the run
detail page. This contract holds the rules of that response, the backend schema
`RunDataResponse`, its generated frontend type and the run time-series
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
- `unified_time` holds at most `max_points` times the number of returned series.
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
| `series_representation` | `acquisition-v2`, required | none |
| `max_points` | integer from 10 to 10000, the point budget of each series | 1000 |
| `quality` | comma-separated quality values | `good,suspect` |
| `metrics` | one exact public metric code; repeat the key for more | every metric |
| `start_hours`, `end_hours` | finite elapsed hours | no bound |
| `rev` | the data revision that the client expects | none |
| `catalog` | the catalog fingerprint that the client expects | none |
| `release` | the server release that the run detail record reports | none |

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
  `bad`. The backend schema refuses an empty set and time-series points outside it.
  The companion query filters assay results by quality.
- `quality_filter` depends on the request and on the deployed default. A new server
  release gives those reads a new cache address.
- The run detail page labels a diagnostic read and offers the control that asks for
  one. It drives one selection into the panel chart, the hover card and the table.
- Run detail and comparison use the markers in
  `frontend/src/components/charts/flagged-markers.ts`. Run-list sparklines draw
  selected `good` and `suspect` points in one line.
- The markers are a hollow circle for `suspect` and a hollow diamond for `bad`. A
  censored assay result at its bound has a hollow triangle: down for `left`, up for
  `right`.
- The client uses the same default set as the server.

`read_channel_series` (`backend/app/services/channel_series.py`) applies the quality
selection before `decimate_series` (`backend/app/services/channel_decimation.py`)
receives the points. Thus `original_point_count`, the end points, the buckets, the
extrema, `median_interval_hours` and the cadence gaps use only selected points. A `bad`
outlier can win a bucket in a diagnostic read. An eligible unavailable observation
breaks the line whatever its quality ([Cadence and gaps](#cadence-and-gaps)).

`quality_exclusions` holds one positive count for each run, series and quality that the
selection left out. The count covers the eligible points inside the metric, hour,
phase and workspace filters, also points with no number. The reduction does not change
it. A series with no selected point still has its count. A request for every quality
gets no exclusions.

On the run list, the headline values and the sparklines use the default set.
[Stored run duration](#stored-run-duration) uses it only for a run without a time origin.
Run data, comparison and scientific series reads include `reading_notes` when a
returned reading has advisory evidence. Its keys are zero-based indexes into the
returned series arrays. A pH calibration note follows its reading through
alignment and reduction. See [Quality and validation flags](measurement-rw.md#quality-and-validation-flags).

The quality counts of the run list include every quality. The diagnostic control of
comparison asks for every quality in a separate fetch and shows a warning. Both plot
surfaces show the excluded counts of each series.

## Reduction

The server keeps the first and last points and the extremes of each bucket. Reduction
can omit drops that fall between the extremes of their bucket.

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

When `N > M` and `M` is odd, the reduction returns at most `M - 1` points.

`original_point_count` is `N`. A series has `downsampled` true when `N > M`. The
response has `downsampled` true when one of its series has. `downsample_method` is
`"minmax"` exactly when the response has `downsampled` true, else `null`. The schema
refuses flags that disagree with the counts.

`decimate_series` is the one production reduction for run data, comparison and the run
list sparkline.

The [bounded-selection fixture](fixtures/run-data-bounded-selection.json) defines the
input rows in insertion order and the expected point IDs. Conformance tests read both
directly from that fixture. Storage refuses infinite values. The bounded-selection
conformance test runs the infinity case only at the algorithm boundary.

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
- A break follows point `i` when a stored interval between kept point `i` and kept point
  `i + 1` is greater than four times `median_interval_hours`.
- A break also follows point `i` when an eligible unavailable observation of the series
  lies between kept points `i` and `i + 1`.
- `breaks` lists `[point_index, reason]` pairs in ascending index order. Indexes are
  zero-based. The last point has no break. Reasons are `cadence` and
  `source_unavailable`. When both apply, the reason is `source_unavailable`.
- `terminal_gap_reason` is `source_unavailable` when an eligible unavailable observation
  follows the last kept point, else null.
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
- The card finds the nearest observation. Each panel row applies its own tolerance.
- Outside tolerance a row shows no value or quality marker. With up to eight rows, the
  card also shows the time of the nearest observation if one exists.
- If every adjacent interval of the nearest observation exceeds the base tolerance, the
  tolerance is half the smaller adjacent interval. This also applies at the first and
  last observation, which have one adjacent interval.
- Local tolerance can show a reading from one side of an outage. With more than eight
  rows, the card can show its value beside the cursor time without its observation time.

## Unavailable observations

A source can report an observation without a usable value: an empty cell, the text
"NaN", an infinity, or text that is not a number. The value condition records which.

- The raw and normalized rows carry `value_condition`. Its values are `finite`, `nan`,
  `pos_inf`, `neg_inf`, `blank` and `invalid_lexical`. The database requires a finite
  `value_numeric` for `finite` and null for other conditions in those rows.
- The measurement tables refuse numeric infinities.
- The curated `measurements` row carries the condition of its normalized row.
  Ingestion stores NaN in curated rows for unavailable values. The database refuses
  a number in those rows and refuses NaN for the `finite` condition.
- A channel row holds the condition of each point. It stores null for the array when
  every point is finite. See [Channel rows](measurement-rw.md#channel-rows).
- Plots and retained reads mark a point unavailable from its channel value condition.
  An unavailable point is not plottable.
- An eligible unavailable observation inside the requested hours breaks the line,
  whatever its quality. See [Cadence and gaps](#cadence-and-gaps).
- If the read asks for `quality=suspect` and an eligible `good` unavailable observation
  lies between two `suspect` points, the response breaks the line there.
- The counts of a series include only points of the selected qualities.
- The tidy CSV reader skips blanks and missing markers such as `NaN`. It refuses
  infinity and numeric overflow.
- The time-series layout-profile reader skips blank value cells and stores non-blank
  missing markers as unavailable readings. It stores the original text in `value_raw`
  and null in `value_numeric`. After trimming and case folding, `nan` and `-nan` have
  condition `nan`, and other markers have condition `invalid_lexical`.
- Another reader of files emits an unavailable value with `value_numeric` null, the token
  in `value_raw` and the condition in `value_condition`.
- An unavailable observation keeps its normalized quality through validation.

`rate:v1` can fit one model using readings on both sides of an unavailable observation.
The evaluator counts an unavailable value that reaches it as `missing_value` when the
request selects its quality.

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
- `RunSummary` carries the same two fields. Comparison draws event bands in the frame
  of the displayed series. In elapsed hours it uses the run origin or the selected
  anchor. A run-relative series without an origin contributes no bands. Clock mode
  uses UTC coordinates and needs no run origin.

`source-interpretation.md` holds the rules for how fermPlot sets the time origin.

## Warnings

`warnings` is always present and holds at most one entry for each code. A run with no
warning returns an empty list.

| Code | Meaning | `count` | `detail` |
| --- | --- | --- | --- |
| `duplicate_timestamp` | Numeric readings repeat a source-relative time within one acquisition, metric and unit | rows that validation flagged | at most 20 groups: `metric`, `time_hours`, `row_indexes`, `acquisition_id`, `columns` |
| `unit_unresolved` | A column whose unit fermPlot cannot use | rows of those columns | one entry for each column: `column_name`, `unit_symbol`, `row_count`, `reason` |
| `unit_mismatch` | One metric returned in two or more stored units | points of those series before reduction | `metric` and its `units` |

- The [source interpretation contract](source-interpretation.md) gives the refusal
  rule for duplicate timestamped readings within an acquisition.
- The warning covers any source-relative clock, including a clock from a layout
  profile or one projected onto a declared origin.
- Validation flags the numeric readings in each repeated group and marks them
  `suspect`. The quality selection and the reduction treat each as its own point.
  The response returns those that remain in series order. The warning counts them all.
- `unit_unresolved` covers a unit symbol that matches no unit (`unresolved`). It also
  covers a unit of another dimension than the metric (`incompatible`).
- Ingestion never curates the readings of such a column, so the plot cannot show them.
  The warning tells the scientist that they exist.
- [Unit resolution](metric-identity.md#unit-resolution) gives the rules that apply
  before curation.
- The first two codes come from the step summaries of the newest completed ingestion
  job of each source. A reading without such a job adds nothing.
- Their query does not scan measurement points. The request filters and reduction
  do not change these warnings.
- `unit_mismatch` depends on the request. The response returns each stored unit as its
  own series and converts no value.
- `unit_mismatch` lists a series with no unit as `null` in `units`.

## Acquisition series

A series is one acquisition with one metric and metric version, effective unit, method,
basis, native origin and coordinate view. The descriptor carries the stable `metric_id`
and the recorded `metric_version`.

- `descriptor` carries those values and the catalog fingerprint.
- `series_id` is `acquisition-v1:` and the SHA-256 of the canonical JSON of the
  descriptor. It leaves out the instrument, channel and technical replicate labels.
- Each series names its acquisition. `observation_origins` aligns with `times`. When
  all points come from one source and column, it carries `kind: source_cell`,
  `data_source_id`, `column_name` and `row_steps`. The first step is the absolute
  zero-based row index. Each later step is the signed difference from the preceding
  returned row index. For other series, the field is an array with one origin per
  point.
- On run data, `qualities` is one value for a uniform series and an array aligned
  with `times` for mixed qualities.
- A generated row ID is never the only identity of an observation.
- Equal times in two acquisitions stay in two series. Reduction, cadence, gaps and
  quality exclusions use the whole series identity.
- A channel row always names its acquisition and metric. Time-series channel exclusions
  in run data and comparison have neither `acquisition_unresolved` nor
  `metric_identity_unresolved` as a reason.
- The time-series readers report no `metadata_incomplete`, `legacy_metric_identity` or
  `missing_relative_time` warning, for the same reason.
- A point whose unit evidence does not admit it counts in `eligibility_exclusions`. The
  reader withholds it before the quality selection and the reduction.
- Eligibility uses the unit evidence that the generation recorded
  (`scientific-unit-evidence.md`). A current catalog default cannot make older evidence
  valid.
- A missing number and the quality are two separate decisions.
- A run list headline or sparkline uses exactly one eligible series. A headline with
  zero or several reports the series count and reason. A sparkline has no reason if
  no candidate metric has numeric data on the page or the run has no summary for it.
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
- Independent assay results carry a series descriptor and the stored observation origin.
- An assay result that a reading also gives is a projection. Examples: it names the
  reading, or it has a source-cell origin in a time-series acquisition.
- A projection is not an independent observation. The response leaves it out and counts
  it in `assay_projection_count`.
- The eligibility check comes before the quality selection. Each has its own field:
  `assay_eligibility_exclusions` and `assay_quality_exclusions`.
- An independent legacy assay without an acquisition counts under
  `acquisition_unresolved` in `assay_eligibility_exclusions`.
- A censored result such as "less than 0.1 g/L" is ineligible as `result_censored`
  (`metric-identity.md`). Another unit or acquisition reason takes precedence.
- The response returns a censored result on `assay_censored_results`, with its
  descriptor and `censoring`, when `result_censored` is its only reason and the request
  selects its quality. `assay_censored_total` counts them. Each one still counts under
  `result_censored` in `assay_eligibility_exclusions`.
- `assay_results` and `assay_result_total` never hold a censored result. Thus no reader
  of the eligible results takes a bound for a number.
- [Compare](run-comparison.md#assay-series) uses the same assay eligibility and quality
  filters for its numeric points from assay acquisitions.
- The run panels and the overlay draw a censored result at its bound with the censored
  marker.
- The response holds at most 5,000 samples, 5,000 eligible assay results and 5,000
  censored ones, in UUID order.
- Each assay lane groups results by descriptor, acquisition, metric, canonical status
  and reported unit. A group gives those common values once. Parallel columns carry
  the result and sample IDs, observation origins, reported and canonical numeric
  values, qualities and censoring. Zero-based `positions` give each result its place
  in the lane's UUID order. The assay endpoints return the full laboratory records.
- `sample_total`, `assay_result_total` and `assay_censored_total` give the exact counts,
  so a cut list is visible.
- The response holds every event, ordered by UTC timestamp with nulls first, then by
  creation time and ID. It holds every phase, ordered by creation time and ID.
- A direct read of assay results keeps the projection mark, so a caller can see it.
- The client keeps or replaces the whole response at once, also when the revision or the
  selection changes. Chart exports use the shown response and load nothing again.

## Channel read boundary

Ingestion stores parsed readings in `measurements_raw` and normalizes mapped readings
in `measurements_normalized`. A reading with an unresolved or incompatible unit does
not become a curated `measurements` row. Ingestion also writes
`measurement_channels` (`docs/adr/0004-channel-rows.md`). Plots, exports and response
jobs read their points from the channels.

Curations are rows in `measurement_point_overrides`. The reader applies them each time
it reads a channel (`measurement-rw.md`, "Point overrides").

One reader serves run detail, comparison, scientific series queries, the run list
summary and the growth suggestion: `read_channel_series`
(`backend/app/services/channel_series.py`). It reads through `fetch_stored_channels`
(`backend/app/services/channel_fetch.py`).

1. The reader fetches only rows of the active workspace and the selected runs, metrics
   and acquisitions. It skips channels wholly outside the requested hours.
2. A channel with `time_source = 'projected'` stores no instants. The reader gives each point the
   time origin plus its elapsed hours (`source-interpretation.md`).
3. The reader applies the point overrides of the applied curation actions. For each field
   the latest action wins.
4. It applies the hour window, phase, eligibility and quality selection and counts the
   points. Series preparation reduces the filtered points when requested.

No reader of points reads the row tables, and no fallback to them exists. A failed
channel read fails the request.

Comparison selects the kept points in series order, on the run's own clock, before event
alignment. It aligns only the kept points, and then orders them by aligned time.
Comparison applies its phase filter before it discovers series. It reports discovered
series that cannot plot in `missing_series` with a descriptor and reason. This can
happen while another acquisition of the metric plots. A requested or found run and
metric pair with no discovered series gets one entry with a null descriptor.

## Run list readers

- `GET /api/runs/summary` uses one shared series read for the page's metric columns
  and sparklines (`backend/app/services/run_summaries.py`).
- `mean` divides the sum of usable values by their count. The sum uses `math.fsum`
  to preserve precision.
- A sparkline has at most 40 points and uses the reduction above.
- The quality counts are the stored points of the run by quality after the point
  overrides. The database counts stored qualities. The reader fetches and recounts
  channels for the run IDs and metric codes with applied quality overrides.
- The `flagged` filter keeps a run with a channel point that is `suspect` or `bad` after
  the overrides (`backend/app/services/flagged_channel_points.py`).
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

- A data revision is a whole number from 0 to 9223372036854775807.
- A new run starts at 0. The first saved change to its plotted data makes it 1.
- `bump_run_data_revisions` (`backend/app/services/run_data_revisions.py`) increases it
  by one.
- The counter never decreases and nothing resets it on a run that exists.
- A change that would exceed the revision limit rolls back.
- The JSON and query form is a decimal string that matches `^(0|[1-9][0-9]{0,18})$`,
  with a value of at most `9223372036854775807`.
- A JSON number, a sign, a leading zero, an exponent, a fraction or a value out of range
  is invalid. A client keeps the string, and JavaScript never converts it to `number`.

The counter covers the stored inputs of a run plot or a comparison:

- curated values, qualities and metrics;
- samples and assay results;
- run events and phases;
- the stored time boundaries that plots and comparisons align on;
- the run's declared organism and strain.

It does not cover the name, the description, the status or the archive fields of the
run. It also does not cover these:

- job state;
- raw or normalized rows without a curated change;
- a mapping change without a reprocess;
- deviation notes, audit trail entries or curation records alone;
- analysis results;
- the global catalogs of metrics, units, organisms, roles and settings;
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
- A failed strict audit write rolls back the data and the increase.
- When the non-strict audit policy drops an entry inside its savepoint, the increase
  still happens if the data change commits.
- A change to one metric invalidates all chart data of the run.
- The counter does not cover the catalog. A cache that depends on the catalog also keys
  on the catalog fingerprint.

Run-list items, comparison run summaries, run detail and run data expose
`data_revision` from the run row. The metric and sparkline endpoint `/api/runs/summary`
omits it. An original change response reports the revision from its publishing
transaction. A replayed curation response reports the affected runs' current
revisions. A change to several runs returns `(run_id, data_revision)` pairs in UUID
order. No response claims a new revision for a change that changed nothing.

## Revision-addressed cache

A client can cache a run data response for a year, because the response at one address
never changes. The address names the data revision, the catalog fingerprint and the
server release.

- A request can carry `rev`, `catalog` and `release`. The server checks each pin inside
  the snapshot before it selects any point.
- Run detail reports the running image's `IMAGE_TAG` as `server_release`. Without an
  image tag, run detail reports null and run data serves no immutable response.
- A `catalog` that is not a SHA-256 digest returns a validation `422`. A digest that is
  not current returns `409 run_data_revision_mismatch` with `current_data_revision` and
  `current_catalog_fingerprint`.
- A `rev` in the wrong form returns `422 invalid_data_revision`.
- A stale `rev` or `release` returns the same `409`. When only the release is stale,
  the client reads run detail again to get the new release.
- The address is the run ID, `rev`, `catalog`, `release`, `series_representation` and
  every selection parameter.
- A successful response with all three pins answers
  `Cache-Control: private, max-age=31536000, immutable`. A successful response missing
  any pin answers `private, no-store`. So do the `409` and `invalid_data_revision`.
- Those responses vary on `Authorization`, `Cookie` and `X-Workspace-ID`. No shared
  proxy may cache them.

`catalog` starts with the SHA-256 of the metric, unit and species rows of the catalog,
in primary-key order with sorted keys. `run_data_catalog_fingerprint` hashes that digest
together with the active registration ID when the registration uses the supported schema.
The rows cover the catalog labels, canonical units, conversions and species formulas
that affect assay admission. The registration covers the active plan's
[absent-unit approvals](scientific-unit-evidence.md#absent-units-adopt-the-canonical-unit-only-by-plan-2026-10-28).
Activating a different registration changes the address even when the run revision and
catalog rows are the same. Registering a plan without activating it leaves the address
unchanged. Series descriptors use the catalog row fingerprint so their IDs match across
Run Data, comparisons and exports.

The owners of a response field are the inputs that can change its value.

| Response fields | Owner |
| --- | --- |
| `run_id` | the address |
| `data_revision`, time origin, samples, events, phases, the warnings of completed generations | data revision |
| returned assay results and their counts | data revision, catalog fingerprint and selection |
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

- The cache key holds the workspace scope, the run, `rev`, `catalog` and `release`.
  It also holds the series representation, metric codes, quality, hour bounds and point
  budget.
- A diagnostic read therefore never reads or writes the entry of a default read.
- A change sets the revision that its own transaction returned before it invalidates
  older keys.
- Tabs of one origin broadcast each newer revision on `fermplot.run-data-revisions.v1`.
- Focus and reconnect read the small run detail record again, so a change from another
  writer reaches each tab.
- A read of a new window keeps the last chart visible, waits for zooming to stop and
  aborts the requests that a newer one replaces.

`GET /api/runs/{run_id}` answers `private, no-cache` with an opaque ETag for that run.
A client compares it only for equality. The ETag changes with the representation version,
run ID, run revision, run update time, catalog fingerprint, server release or linked
organism update time. Vessel assignments and edits advance the run revision. The
[scale descriptors](run-calibrations.md#vessels-and-scale-descriptors) accompany the
run detail. A request whose `If-None-Match` equals it answers `304` with no body.

The frontend keys the run record by principal, workspace and run ID. It sends the cached
ETag on each read. A record with an older revision than the cached one does not replace
it. A detail read can advance the current revision while reading entries stay under their
own keys. Explicit revision installation removes older reading entries.

## Scientific snapshot

Run detail, run data, comparison and the growth suggestion use a repeatable-read, read-only
snapshot independent of authentication (`backend/app/db/database.py`).

- One snapshot gives the revisions, the points, the warnings and the alignment inputs. A
  writer that commits meanwhile cannot change the response.
- A revision that the snapshot does not hold returns the `409` above. Otherwise the
  whole snapshot is valid.
- The preparation budget is 10 seconds, with at most 5 seconds per statement and
  250 milliseconds per lock wait. The deadline applies at statement and commit
  boundaries. It does not bound connection checkout, network failure or rollback
  cleanup, and it does not interrupt Python processing.
- Run detail, run data and comparison close the scientific snapshot before sending the response.
  A spent budget or lock timeout returns `503 scientific_read_unavailable` with
  `Retry-After: 1` and `private, no-store`.
- The growth suggestion closes its snapshot at the end of the request. Its response
  may already have gone out when the commit deadline expires.

## Comparison pins

The comparison contract defines [pins, fingerprints and freshness](run-comparison.md#pinned-scientific-inputs-and-freshness).

## Run export bundle

`GET /api/runs/{run_id}/export` returns a ZIP file with the data of one run
(`backend/app/services/run_export.py`). `include` selects its parts.

- The manifest records format version 3 and the dataset protocol `scientific-dataset-v2`.
  It also records the series representation, the data revision and the catalog
  fingerprint.
- The manifest records the selection: every quality, full resolution, the frame relative
  to the run, and ineligible values withheld.
- `run.json` is the `RunDetail` that the run detail route returns, from the same
  function (`run_detail_read`). It carries `origin_ts_utc`, `origin_kind`, `organism` and `strain`.
- `timeseries.csv` uses channel points after overrides. The manifest's
  `metric_versions` lists the metric codes and versions of the channel rows.
- Each `timeseries.csv` row is one stored point, eligible or not, with its ineligibility
  reason from the evidence and reviews of its channel.
- An eligible unavailable point keeps its row, its quality and a `nan` value. An
  ineligible point has a blank value, also when the point is unavailable.
- The rows follow the metric code, the acquisition, the time, the data source, the
  source row and the column.
- `timeseries.csv` holds no `acquisition_unresolved` or `metric_identity_unresolved` row.
  `metric_versions` holds no null metric code.
- Each row of `timeseries.csv` carries the series descriptor, acquisition ID,
  observation origin and any ineligibility reason. Its `reading_notes` cell holds
  a JSON array of advisory notes or is empty. An assay with unresolved
  acquisition can have blank acquisition and descriptor fields and a null origin.
- Each `events.csv` row keeps the source label in `event_type`. After `created_by`,
  the row ends with `event_kind`, `kind_origin`, and `trigger` in that order.
  The origin and trigger contain JSON. A missing trigger is JSON `null`.
- An assay row keeps its reported value and unit, and `censoring` (`left`, `right` or
  empty). It also carries the sample's `sample_volume_ml`, `withdrawal_kind`, and
  JSON `kind_origin`. The manifest counts the projections, and `assays.csv` never
  repeats one.
- Only an active workspace admin can receive `audit.jsonl`. If another caller requests
  it, the manifest marks the component omitted and gives the reason.
- The manifest records the CSV formula escaping rule. The exporter checks the
  first character after leading spaces for `=`, `+`, `-`, `@`, tab or carriage return.
  It prefixes matching text with an apostrophe and leaves plain signed numbers alone.

The server builds the whole ZIP in a new snapshot, into a private temporary file that
only its owner can read.

- The limits are 64 MiB of uncompressed parts in total, 64 MiB of ZIP file and 10
  seconds. The 5-second statement and 250-millisecond lock limits also apply.
- A file over the limit returns `413 run_export_too_large`. A spent deadline returns
  `503 scientific_read_unavailable`.
- The build reads one metric's channel points at a time. It pages other rows in
  batches of at most 1,000 and checks the deadline as it copies 64 KiB source chunks.
- The ZIP body starts after the build and the scientific snapshot finish. Delivery
  answers `private, no-store`. The request's authorization session closes after
  delivery.
- The server deletes the file after delivery, after a failure and after a disconnect.
- A copied source file with a stored SHA-256 must match it. A difference returns
  `503 source_checksum_mismatch`.
- A source without a stored checksum carries `unverified_source`. A stored path alone
  does not prove the content.
- Each source file in the manifest names its `data_source_id`. The `observation_origin`
  of a `timeseries.csv` row names the same ID.
- Each source in the manifest names the source profile revision that read it and the
  `sheet` it read. Both are `null` when no profile read the source.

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

## Run charts

The Data tab of a run groups series by coordinate view in both Panels and Overlay.

- Panels shows each selected series or manual assay marker group in its own panel.
- Within each coordinate view, Overlay uses the first two unit groups in its series
  order, with one y-axis for each group. The unit ID and symbol in the series
  descriptor identify the group.
- Overlay names the remaining series. Panels shows them.

## Analysis runs

`GET /api/analysis-runs` and `GET /api/analysis-runs/{id}` return a stored analysis run
with every result that it stored, whatever its method version or result types. The API
returns the stored `quality_filter`, which is `null` if the record has no quality
selection. Current retained response executions store their effective quality selection
in this field.

## Growth rate window

`GET /api/runs/{run_id}/growth-suggestion` suggests one exponential growth window on a
run and the log-linear rate of the chosen metric over it.

- The server calculates the suggestion on each read and stores nothing: no analysis run,
  no result, no job, no receipt.
- The data revision of the run does not change. The route needs no capability and no
  pilot catalog plan.

**The search** (`backend/app/services/growth_window.py`). The search reads the finite,
positive observations in time order.

- Observations at the same time enter or leave a window together. Their row order
  cannot change the choice.
- For each distinct start time, the candidate is the shortest closed interval with at
  least `min(5, n)` observations whose fitted log-linear change reaches a doubling.
- The condition is `slope * (t_end - t_start) >= ln 2`. A candidate qualifies with R² of
  at least 0.95.
- The search selects the qualifying candidate with the largest slope. Among slopes
  within a relative 1e-9 of it, it selects the earliest.
- There is no minimum rate and no fallback. With no qualifying candidate, or fewer than
  three positive observations, there is no window and no number.
- The search stops before it would make more than 33,554,432 window checks. Each window
  whose sums the search reads costs one check. Each pruning bound reads sums for two
  windows and costs two checks. Exhaustion leaves the existence of a window unknown.

**The number.** The rate is `rate:v1` with `fit=log_linear` (`scientific-specifications.md`)
over the chosen window as one closed interval.

- The evaluator (`scientific_methods.evaluate`) calculates it. The search only chooses
  the interval, and no other fit reaches the response.
- The API's `rate` carries the `outcome` and `reason` of the evaluator unchanged, with
  `value`, `r_squared`, `n` and the selected fit's `standard_error`.
- The unit is `1/h`, and `doubling_time_hours` is `ln 2 / value`. Values stay in the unit
  of the series.
- The evaluator receives every point of the series with its quality. `accounting` counts
  points of another quality as `quality_excluded`.
- `outside_window` counts observations of a selected quality with a non-missing value
  and a time outside the window.
- `search_nonpositive_excluded` counts the selected finite observations that the search
  skipped because they are not positive.

**Which series.** The route selects the series by metric identity
(`metric-identity.md`, "Quantity kind and species"), never by `analysis_role`.

- Without `metric_id`, the route searches active optical density metrics and active
  concentration metrics for `biomass` or `viable_cells` that hold a usable number.
  The slope of ln(OD) uses the optical density readings directly.
- `available_metrics` lists every metric with a usable number on the run. The picker
  uses that list, and `metric_id` can name any metric in it.
- A usable number is a plottable channel point or an eligible numeric assay result
  with a time on the run clock. The route can use the sample's wall-clock time when
  the run has an origin.
- Within a metric, channel series with usable numbers take precedence. The route
  considers its assay series only when none of its channel series holds a usable number.
- A log-linear fit requires positive conversion factors and zero total offset. An
  incompatible unit such as °C returns `log_unit_incompatible` before the search.
- The channel reader applies point overrides and eligibility. The assay reader uses the
  same exclusions as the Data tab and reads canonical values at sample collection times.
  The route reads the run's metrics at every quality and applies `quality` to
  series choice, search and evaluation.
- Acquisition, metric version and unit distinguish channel series. Assay series also
  distinguish method. The suggestion fits one series at a time and takes no acquisition
  parameter.

**Quality.** `quality` is `good` (the default) or `good,suspect`. It selects the points
that the search reads and the points that the evaluator includes.

**Outcomes.** A successful request answers `200` with one `outcome`.

| `outcome` | Meaning | Carries |
| --- | --- | --- |
| `suggested` | A window was found | `metric`, `acquisition`, `unit`, `window`, `rate`, `accounting` |
| `no_window` | The selected metric has no numeric points at the requested quality, or the search found no qualifying window | `metric` and, when one series holds a selected number, `acquisition` and `unit` |
| `search_budget_exceeded` | The search used its check budget before it could decide | `metric`, `acquisition` and `unit` |
| `log_unit_incompatible` | The unit conversion chain cannot support a log-linear fit | `metric`, `acquisition` and `unit` |
| `no_biomass_metric` | No candidate metric holds a number on the run | `message`, naming what the search looked for |
| `metric_choice_required` | Several candidate metrics hold a number | `candidates`, one per metric |
| `series_choice_required` | Several series of the metric hold a selected number | `metric` and `candidates`, one per series with its `acquisition` and `unit` |

`rate.value` is null when the evaluator returns no value over the window. `rate.outcome`
and `rate.reason` say why.

The run Analysis card shows the window, point estimate, doubling time, R² and sample count.
It labels the rate estimate “Exploratory” and includes the metric name on the rate and
doubling time. The search and fit use the same data, and choosing the steepest qualifying
slope favors higher estimates. The card omits standard errors and intervals pending
validation of the window selection and its uncertainty. A concentration rate excludes dilution
by feed, so its slope can differ from the culture's growth rate.

**Refusals.**

- A run that the caller cannot see is the generic `404 not_found`.
- A `metric_id` outside the run's `available_metrics` returns `404 metric_not_found`.
- Another `quality`, also `bad`, and a `metric_id` in the wrong form are
  `422 invalid_growth_suggestion_request`.
- The route refuses delegated credentials (`backend/app/core/delegated_inventory.py`).

The response also carries `run_id`, the `data_revision` of the run, the `quality` used
and the `evaluator_version`.

## Value-fidelity oracle

The [value-fidelity fixture](fixtures/value-fidelity/README.md) covers each CSV cell
from raw storage to run data and comparison responses. The
[source interpretation contract](source-interpretation.md#value-fidelity-oracle)
gives the rule for changing its expectations.

## Enforcement

| Surface | Where | What it enforces |
| --- | --- | --- |
| Backend schema | `backend/app/schemas/run_series.py` (`RunDataVariable`), `backend/app/schemas/runs.py` (`RunDataResponse`) | equal column lengths, ascending `times`, sorted unique `unified_time` that holds each series time, counts and flags that agree, ordered break indexes, a non-empty `quality_filter` that holds each returned time-series quality |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`get_run_data`, `compare_runs`, `get_run`) | parameter checks, the default quality set, cache pin checks, cache headers |
| Series reader | `backend/app/services/channel_series.py` (`read_channel_series`) | channel rows only, overrides, eligibility and quality before counts and reduction |
| Reduction | `backend/app/services/channel_decimation.py` (`decimate_series`) | the reduction, the cadence and the breaks |
| Reference | `backend/tests/downsample_reference.py` (`downsample_series`) | an independent copy of the reduction for tests |
| Frontend adapter | `frontend/src/lib/api/endpoints/run-series.ts` | decodes the OpenAPI columns into point origins, qualities and gap flags and reasons, checking column lengths and row indexes |
| Frontend parameters | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataParams`) | the parameters of the route |
| Chart | `frontend/src/components/charts/run-time-series-options.ts` | pairs `times[i]` with `values[i]` |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | the panel view gives both counts for each reduced series. The diagnostic label applies to both layouts |

```bash
make test-unit TEST_PATHS='tests/test_runs_api.py tests/test_downsample.py tests/test_run_data_quality_defaults.py'
make test-integration TEST_PATHS='tests/test_retained_measurements_property.py tests/test_unavailable_observations.py tests/test_run_data_snapshot_race.py'
make ci-frontend-static
make test-frontend FRONTEND_TEST_PATHS=src/components/charts/__tests__/run-time-series-options.test.ts
```

## Event kinds and operation modes

An event keeps its source label in `event_type` beside its catalog code in
`event_kind`. The default rule `event_kind_from_label` version 1 case-folds and
trims the label for lookup against active aliases. A label without a matching
alias receives `unassigned`. The rule origin records the original label, rule ID,
and version. A scientist's declaration records their actor, principal ID, and time.

The run data and comparison responses carry each event's `event_kind`. A chart gives the
label line above the plot to a contamination first, then to the process milestones. Next
come inoculation and the final harvest, which the ends of the data already show. A label
never slides to make room for a lower-ranked one, and a leader runs only a short way under
another label. The chart leaves out a label that cannot fit, keeps its rule, and the hover
card names it. The chart sets a contamination label in a heavier weight. When the axis title
names the event at hour 0, the chart draws no rule or mark for that event. An event with a
rule names the axis before an event drawn as a ring, and an incident never names it. When
Compare aligns the runs to an event, the axis title names that event and no other event
replaces it. The chart then draws nothing for the aligned event in any run.

The incident kinds are `antifoam_addition`, `foam_out`, `utility_upset` and
`probe_calibration`. A chart draws each incident as a filled mark at the top of the plot,
with no rule or label. The hover card names it. The chart draws an event of kind
`unassigned` the same way, as a ring. Compare marks these events and a contamination where
they happened in each run. An event of kind `unassigned` takes the kind its type has in
another run of the cohort.

The global catalogs at `GET /api/event-kinds` and `GET /api/operation-modes`
are available to authenticated readers in position order. Codes are stable
identities. Retired rows remain readable for existing records, and commands
refuse them as choices.

Transfer and induction events accept an optional trigger. A time trigger records
that the event followed a schedule. A measured criterion records a metric ID
or name, a comparison operator, and a finite numeric threshold. Other event
kinds require a null trigger.

The run detail read exposes the declared `operation_mode` and its origin.
The run list and its operation mode filter use the declared code.
Null means the mode has no current declaration. A mode can come from an
explicit source declaration or a scientist. Existing source metadata with a
recognized mode alias carries forward with its original label and a
`corpus_manifest` source origin. Corpus adoption fills the mode from the manifest
when the run has no mode or origin. A scientist can clear the mode and retain
the origin of that decision.

`PATCH /api/runs/{run_id}/events/{event_id}` sets an event's kind and trigger.
`PUT /api/runs/{run_id}/operation-mode` sets or clears the operation mode.
Both commands require the scientist role, an `Idempotency-Key`, and an
`If-Match` value of `"run:<run_id>:<data_revision>"`. Changed declarations
advance the run data revision.

## Off-gas rates

A run can declare one gas source with `PUT /api/runs/{run_id}/gas-source`.
A workspace scientist sends an `Idempotency-Key` and gets a run command receipt.
The command stores the declaration in `run_gas_sources`. It records who changed
it and the before and after values in a `run_gas_source` audit entry. A change
advances the run's data revision once. Repeating the same declaration leaves the
revision and audit history as they were.

The request's `gas` field takes the closure's
[composition form](scientific-specifications.md#gas-form). It declares named inlet
lines and the outlet, with a dry or wet basis. It includes water fractions when
needed and measured outlet flow or inert fractions when available. Each metric
input selects one eligible measurement acquisition or explicitly binds an
acquisition on this run. Use `{"constant":0.2095}` for oxygen and
`{"constant":0.0004}` for carbon dioxide to declare dry air. The optional
`volume_l` declares a positive fixed working volume in liters. The
[gas unit evidence rules](scientific-unit-evidence.md#gas-flow-2026-11-27)
apply to process flows.

A workspace viewer can read the stored declaration with
`GET /api/runs/{run_id}/gas-source`, even if a declared channel is unavailable.
`GET /api/runs/{run_id}/gas-series` returns the derived and reported series to a
workspace viewer. An unusable channel reference gives `422 gas_source_invalid`
with the field name and message. Both reads give `422 gas_source_missing` when
the run has no declaration. All three operations give the generic
`404 not_found` for a run outside the caller's workspace.

The derived series share the outlet oxygen channel's elapsed-hour grid. The
reader uses the current curated channels and default quality selection. The reader
uses equal times or interpolates between two eligible readings for other inputs.
Interpolation stops at an unavailable observation or a cadence gap. It does
not extend beyond a channel's readings. More than one reading at an elapsed hour
makes the gas input ambiguous.

The read uses the closure's [gas exchange calculation](reactor-gas.md#outlet-flow)
at each outlet knot. It selects measured outlet flow, the measured inert ratio,
or the remainder in that order. Gas exchange uses the fractions on each flow's
basis. An exchange refusal leaves the affected point empty with its reason.

| Metric | Unit | Value |
| --- | --- | --- |
| `vessel_our`, `vessel_cer` | mol/h | Whole-vessel OUR and CER |
| `our`, `cer` | mmol/(L·h) | Rate divided by working volume, in millimoles |
| `rq` | mol/mol | CER divided by OUR |
| `o2_uptake_total`, `co2_release_total` | mol | Running trapezoid of the vessel rates |
| `oxygen_transfer_capacity` | mmol/(L·h) | [Oxygen transfer capacity](reactor-gas.md#oxygen-transfer) |
| `kla` | 1/h | kLa using freshwater solubility at the calibration temperature and pressure |

For volume-normalized rates, the declared `volume_l` takes precedence. Otherwise
the read uses the run's [working volume source](run-volume.md). Where its series
has no usable volume, the normalized points carry `volume_unavailable`. The
reader omits the normalized series if the run supplies neither basis or the
volume source measures a gassed level.

The oxygen drop is the flow-weighted inlet oxygen fraction minus the outlet
oxygen fraction, with each fraction on its flow's basis. RQ is hidden below a
0.05 percentage point oxygen drop
(`oxygen_drop_below_threshold`) or at nonpositive OUR
(`non_positive_oxygen_uptake`). Other missing or invalid inputs carry
`input_unavailable` or `invalid_gas_input`. The cumulative amount starts at zero
at the first valid rate and integrates on the outlet oxygen grid. An unavailable rate or an outlet cadence gap leaves
later cumulative amounts unknown (`cumulative_gap`).

Each computed series has `origin: derived`. Eligible controller rates, cumulative
gas exchange, and RQ have `origin: reported`. They retain their acquisition, unit
and elapsed-hour grid. Compare values when their definitions match. At a reported
RQ reading, fermPlot compares it to the derived RQ, using the same interpolation
rule when the clocks differ. When both
values are positive and the reported-to-derived ratio is within 1% of 44.01/32.00,
the reading carries `flag: "consistent with a mass basis"`. The flag does not
change the reading.


A scientist opens **Gas source** in the run actions menu to declare or correct these
inputs. The Data tab shows off-gas panels with the units each series carries. Derived
panels say **Derived** and the controller channel names carry **Reported**. Hover over a gap
to see its reason or over a marked controller RQ point to see the basis flag.

## Working volume sources

Each run can declare one [working volume source](run-volume.md). A reconstructed
source states whether its volume series counts gas exchange and evaporation. It can
also declare an evaporation channel or a constant evaporation rate with its source.
The [reactor balance](reactor-balance.md#inputs) uses that declaration when it reads
the run's working volume.

## Opening amount declarations

`GET /api/runs/{run_id}/opening-amounts` lists the current zero declarations by species
code. `PUT` on that resource declares zero for one catalogue species with a reason of
1 to 500 characters after trimming. The workspace scientist supplies the species
and reason. The command records the actor and time.

The form checks a named catalogue species with `GET` and `check_species`. The check
returns `409 inoculation_event_missing` with the recorded event count when the run
has no unique timed inoculation on its elapsed clock. Without a declaration or a
concentration assay in the window, the check returns `409 opening_amount_missing`
for species outside the supplied-later rule. The
[formation balance](reactor-balance.md#opening-amount-for-run-formation) determines
which assays and deliveries it can use for a calculation.

`PUT /api/experiments/{experiment_id}/opening-amounts` applies the same body to every
run owned by the experiment in one command and receipt. A repeated reason leaves the
declaration, data revision and audit unchanged.

`DELETE` on either resource with `/{species}` appended removes that species' current
declarations on the targeted runs. If there is no matching declaration, it returns the
generic `404 not_found`. Each changed run advances its data revision once and records
the declaration in the audit before value. An archived target run refuses a write with
`opening_amount_run_archived` and its run ID. All writes require a workspace scientist
and an idempotency key. A retry with the same key replays the committed receipt.
The [formation balance](reactor-balance.md#opening-amount-for-run-formation) uses a zero
declaration when there is no opening assay.
