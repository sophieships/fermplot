# Run Data Contract

**Status:** Locked on 2026-05-08

This contract covers `GET /api/runs/{run_id}/data`, the backend `RunDataResponse`
schema, the frontend type generated from it, and the run time-series chart.

## Contract Summary

- The response contains one run-level `unified_time` array: the sorted union of all
  returned measurement timestamps after quality filtering and optional downsampling.
- Each variable contains its own sparse `times` and `values` arrays. Those arrays must
  have the same length, and each `times[index]` pairs with `values[index]`.
- Variable `times` arrays are sorted in ascending order.
- A variable is not required to have a value at every `unified_time` entry. This is
  intentional because uploaded bioprocess CSVs can contain variables sampled at
  different frequencies.
- Every variable timestamp must be present in `unified_time`.
- Supported query parameters are `max_points` and `quality`. The endpoint does not
  currently support per-variable filtering or start/end time windows.

## Enforcement

Each bullet above is enforced in code, not by convention. The five sites:

| Surface | Where | What it enforces |
| --- | --- | --- |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | `times` and `values` are equal length, `times` is sorted ascending, `unified_time` is sorted and unique, and every variable timestamp is present in `unified_time`. |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`/runs/{run_id}/data`) | Serves the sparse per-variable series and applies quality filtering and `max_points` downsampling before the schema validates. |
| Frontend types | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataResponse`, `RunDataVariable`) | Generated from the backend schema in the OpenAPI snapshot. The frontend does not re-check these invariants on arrival; a renamed or retyped field fails `bun run typecheck`. |
| Frontend API params | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataParams`) | Advertises `max_points` and `quality` only -- the two parameters the endpoint accepts. |
| Chart rendering | `frontend/src/components/charts/run-time-series-options.ts` | Pairs `variable.times[index]` with `variable.values[index]`, never with `unified_time[index]`. Consumed by `run-time-series-chart.tsx`. |

## Verification

Use these checks from the documented working directories:

```bash
cd backend && uv run pytest tests/test_runs_api.py
cd frontend && bun run typecheck
cd frontend && bun run test:run src/components/charts/__tests__/run-time-series-options.test.ts
```

Broader PR validation should also run the repository's backend and frontend check
commands before merge.

## Per-variable min/max downsampling amendment (2026-08-25)

This amendment changes how `max_points` is applied. Everything above still
holds; the notes below say what `max_points` now means and what the response
carries.

- `max_points` caps **each variable independently**. A variable with fewer
  stored samples than `max_points` is returned whole, no matter how densely
  another variable on the same run is sampled. The superseded behaviour
  decimated the `unified_time` union and then kept each variable's points only
  where its timestamp survived, which reduced a 25-point offline series beside a
  50,000-point probe to roughly zero points.
- `unified_time` is now the sorted union of the timestamps actually returned
  across variables. Because each variable is capped on its own axis, that union
  **may exceed `max_points`** — up to `max_points` times the number of
  variables. `max_points` is a per-variable cap, never a cap on `unified_time`.
- Decimation is extrema-preserving min/max bucketing
  (`backend/tests/downsample_reference.py`). The series is split into equal-count
  buckets and the minimum and maximum of each bucket are kept, along with the
  first and last sample. A single-sample excursion — a DO crash, a pH spike —
  therefore survives.
- Every returned point is still a stored measurement. No value is interpolated,
  averaged, or resampled onto a synthetic grid, so the `sparse`/`interpolation:
  none` posture of the comparison contract holds here too. Measurements with a
  missing or NaN value are dropped before bucketing rather than competing as
  extrema.
- The response says when it reduced data. Each variable carries
  `original_point_count` (stored samples before decimation) and `downsampled`;
  the response carries `downsampled` (true when any variable was reduced) and
  `downsample_method`, which is `"minmax"` exactly when `downsampled` is true
  and `null` otherwise. Schema validators reject a flag that disagrees with the
  counts.

### Enforcement (amended)

| Surface | Where | What it enforces |
| --- | --- | --- |
| Downsampler | `backend/tests/downsample_reference.py` (`downsample_series`) | Output is at most `max_points` real samples, sorted ascending, retaining the first, last, global minimum and global maximum; missing values are dropped, never interpolated. |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | Adds `original_point_count` >= returned points, `downsampled` consistent with those counts, and `downsample_method` set when and only when the response is downsampled — on top of the length, ordering and `unified_time` membership rules above. |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`/runs/{run_id}/data`) | Applies `max_points` per variable through `downsample_series` and rebuilds `unified_time` from the kept timestamps. |
| Frontend types | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataResponse`, `RunDataVariable`) | Generated from the backend schema, so the fields carry the backend's types. |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | Shows a notice with the returned and original counts when and only when `downsampled` is true. |

### Verification (amended)

```bash
cd backend && uv run pytest tests/test_downsample.py tests/test_runs_api.py
cd frontend && bun run typecheck
```

## Bounded-query and deterministic-extrema amendment (2026-08-28)

This amendment supersedes the original summary statement that per-variable and
time-window filtering are unsupported, and the original enforcement-table claim
that frontend `RunDataParams` advertises only `max_points` and `quality`.
Everything else above remains in force except where the more exact selection
rules below replace an earlier description of equal-count bucketing.

### Additive filters and validation

- `GET /api/runs/{run_id}/data` additionally accepts repeated `metrics` query
  keys and optional `start_hours` and `end_hours`. Omitting `metrics` selects all
  metrics; omitting either bound leaves that side of the time range unbounded.
  Omitting all three preserves the existing response shape and filter domain,
  with scientifically equivalent retained stored points under the deterministic
  rules below.
- Each `metrics` occurrence is URL-decoded and then trimmed. Any blank
  occurrence makes the whole request malformed and returns
  `422 invalid_metric_filter`, including a blank mixed with nonblank values. Nonblank selectors are exact,
  case-sensitive public metric identifiers. Identical trimmed selectors are
  deduplicated in first-occurrence order. An unknown nonblank selector is valid,
  not a validation error; it simply matches no series. Known and unknown
  selectors may be mixed, and the known matches are still returned.
  First-occurrence order governs selector normalization only; it does not
  reorder `variables`, which retain the endpoint's existing deterministic
  public-variable ordering.
- A supplied time bound must parse as a finite number. A malformed value is a
  validation `422`; NaN, positive infinity, and negative infinity return
  `422 invalid_hour_window`. Bounds are inclusive:
  `start_hours <= time_hours <= end_hours`, so equal bounds and duplicate points
  on either boundary are valid. `start_hours > end_hours` returns
  `422 invalid_hour_window`.
- Existing `max_points` and `quality` defaults and validation remain unchanged.
  Metric, quality, and time-window filters apply before counting or reduction.

### Exact sparse reduction

Reduction is independent for each run and public variable. It preserves only
real stored sparse measurements: it never interpolates, averages, resamples, or
creates a synthetic point. Points without a number are excluded
before the plottable-point count, endpoint selection, bucketing, and extrema
selection. A selected run-detail variable with no plottable rows after all
filters is omitted.

For one filtered plottable series, sort the stored points by `time_hours`, then
data source, source row index and source column; duplicate timestamps are distinct
stored points and are not collapsed. Let `N` be the resulting row count and `M` the
per-series point budget:

1. If `N <= M`, emit all `N` rows in source order.
2. Otherwise pin source indices `0` and `N - 1` and exclude those rows from
   bucketing. Set `B = floor((M - 2) / 2)` and let the interior length be
   `L = N - 2`.
3. For each zero-based bucket `b` where `0 <= b < B`, its interior ranks begin
   at `floor(b * L / B)`, inclusive, and end at
   `floor((b + 1) * L / B)`, exclusive. Select the minimum and maximum numeric
   value in that bucket. Equal minima or equal maxima select the earliest row in
   source order.
4. Union the pinned and selected points, then emit every selected point
   exactly once in source order. If a bucket's minimum and maximum are the same
   point, it is emitted once.

The first and last plottable points therefore always survive reduction. An odd
`M` intentionally has no one-point bucket: the result may contain at most
`M - 1` points. Equal-count bucketing such as `ntile()` is not an equivalent
boundary rule and must not replace this floor arithmetic.

`original_point_count` is the filtered plottable `N`, before reduction.
Per-variable `downsampled`, response-level `downsampled`, and
`downsample_method` retain their existing meanings: a variable is downsampled
when `N > M`, the response is downsampled when any returned variable is, and the
method is `"minmax"` exactly for a downsampled response and `null` otherwise.

[`fixtures/run-data-bounded-selection.json`](fixtures/run-data-bounded-selection.json)
is the canonical input/expected-ID oracle for these rules. Its IDs name the
fixture's rows; a test stores the rows in ID order, so an ID tie-break and the
source-row tie-break agree. Conformance tests must consume its insertion-
ordered rows and expected IDs directly; a separate test-only expected-ID table
is not permitted. Storage refuses an infinite value, so the infinity case is
checked against the algorithm alone. The fixture covers floor boundaries, odd-budget underfill,
equal extrema, reverse-inserted duplicate timestamps, NULL/NaN exclusion, and
post-filter counts.

### Channel read boundary

The run-detail path, the comparison measurement path and scientific series queries
read through one channel reader (`backend/app/services/channel_series.py`). One
statement fetches the channel rows of the selection with their point arrays in
PostgreSQL's binary array form; it applies resolved-workspace ownership, run, metric
and acquisition, and leaves out a row that lies wholly outside the requested hour
window. A channel whose time is projected stores no instants; the reader gives
each point the run origin plus its elapsed hours
(`source-interpretation.md`, "Projected instant amendment"). The reader then
lays the applied point overrides over the stored points
(`measurement-rw.md`, "Point overrides") and applies quality, the hour window, the
comparison phase, eligibility, the counts and the reduction above to the arrays.

No `Measurement` entity is hydrated and no row table is read for points. There is no
alternate path, feature gate, retry or fallback to the row tables: a failed channel
read fails the request explicitly.

The run-list summary (`GET /api/runs/summary`, `backend/app/services/run_summaries.py`)
reads its metric columns and its sparkline through the same reader, in one read for
the page, and decimates the sparkline with `decimate_series`. Its quality counts are
the stored points of the run's channel rows by quality after point overrides: one
statement counts each channel's sparse quality array, and only a channel with an
applied quality override is fetched and counted point by point. A curated row with
no channel form is therefore not in any summary count: a row without a metric or an
acquisition is neither a quality count nor an `excluded_observation_count`. `mean`
is the exactly rounded sum of the usable values divided by their count, so it can
differ from the former SQL average in the last bit.

The growth suggestion (`GET /api/runs/{run_id}/growth-suggestion`,
`backend/app/services/growth_suggestion_read.py`) reads its series through the same
reader, in one read of every quality, and never reduces the points ("Growth rate
window").

The run list's `flagged` filter (`backend/app/services/flagged_channel_points.py`)
keeps a run that holds a channel point whose quality after point overrides is `suspect`
or `bad`.
It is one SQL predicate and fetches no point array: a channel qualifies when an
applied override flags one of its points and no later applied override sets that
point's quality, or when it stores more flagged points than it has points with an
applied quality override among them. A run has a curated generation
(`has_curated_generation` on the run read, and the status-move fences of ADR-0006) when
it holds a channel row or an assay result. A curated row with no channel form no longer
flags a run or makes a curated generation.

Run detail with no remaining plottable variables returns `variables: []`,
`unified_time: []`, `downsampled: false`, and `downsample_method: null`.
Comparison keeps its existing `missing_series` representation and its existing
per-series flags and warning behavior for requested **or discovered** run/metric
pairs with no remaining points. Its phase predicates apply before retained-ID
selection. Comparison buckets and retained IDs are computed from persisted
`Measurement.time_hours` and `Measurement.id` before event-anchor
transformation. Event-anchor alignment is applied only to retained rows, after
which the comparison contract's existing final aligned-time ordering applies.
The reduction source order is therefore the pre-alignment persisted-time order;
comparison request ordering, compatibility, metadata, legacy-identity, and
warning contracts are otherwise unchanged.

## Run data revision amendment (2026-08-29)

Every run has one authoritative scientific-freshness counter,
`runs.data_revision`. It is a non-null PostgreSQL `BIGINT` with a permanent
default of zero and a nonnegative check. Existing runs and newly created empty
runs start at zero; the first successfully committed plot-visible mutation
makes the value one. A mutation increments the counter with atomic database
addition. The counter is monotonic, is never reset on a surviving run, and never
wraps: an increment past PostgreSQL's signed `BIGINT` maximum fails the whole
mutation.

The JSON and query-wire representation is a canonical decimal string matching
`^(0|[1-9][0-9]{0,18})$` and whose numeric value is at most
`9223372036854775807`. A JSON number, sign, leading zero, exponent, fraction, or
out-of-range decimal is invalid. Clients must validate and preserve the string;
in particular, JavaScript must never coerce it to `number`.

### Scientific identity and invalidation scope

The counter covers persisted inputs that can change a run plot or a comparison:

- curated measurement values, quality, and metric identity;
- samples and assay results used as plot overlays;
- plotted run events and process phases;
- persisted temporal boundaries used for plot or comparison alignment; and
- the run's declared organism and strain.

One successfully committed logical mutation increments once per distinct
affected run, regardless of its measurement, sample, assay-result, event,
phase, file, or batch count. This rule covers normal ingestion, assay ingestion,
forced or explicit reprocessing, curation corrections and reversal, metric
remap and remap reversal with reprocessing, manual sample and assay-result
writes, event and phase writes, corpus load and timestamp repair, and empty-upload
recovery. A compound
remap/reprocess is one logical mutation and increments once, not once for each
internal phase. `docs/contracts/workspace-writer-inventory.md`, "Run data
revisions", assigns the transaction owner for each flow; lower-level services and
bulk primitives do not increment independently.

The increment is staged in the same transaction as the scientific writes.
Rollback or failure therefore leaves the prior revision, including when a
separate transaction records failed queue, job, or ledger state. A request that
changes no persisted plot-visible state does not increment. Ledger-only actions,
identical-value updates, retries that reconcile already-completed work, and
dry-run or no-op operator passes likewise leave the revision unchanged.

For an audit-bearing mutation, the owner attempts the audit write after the
scientific writes and before the revision increment. A strict audit failure
aborts the transaction, including its scientific writes and revision. When the
established non-strict policy allows an audit write to be dropped inside its
nested savepoint, that drop does not suppress the revision increment if the
scientific state commits.

Invalidation is deliberately coarse: changing one metric invalidates all chart
data for the run. `data_revision` identifies the run's scientific and plot
inputs, not every descriptive byte that happens to share a response. It excludes
run name, description, status, and archive metadata; queue and job state;
raw/normalized staging without a curated or overlay-visible change; mapping
confirmation or edits without reprocessing; deviation notes and audit or
curation ledger rows alone; analysis and derived output; global metric, unit,
organism, role, and settings catalogs; and deletion of a run. A deleted run has no
surviving counter to increment or reset. Because global metric-catalog identity
is outside this counter, any future cache that depends on catalog changes needs
a separate freshness dependency.

### Response exposure

Run summary, detail, and data responses expose `data_revision` from the
workspace-scoped `Run` already required by the request; revision exposure does
not add a child scan or a second run query. A plot-changing mutation response
uses the exact revision returned by the atomic increment statement and never a
post-commit reread. Multi-run mutation responses expose the returned
`(run_id, data_revision)` values in canonical UUID order. No response may claim
a new revision for a no-op or ledger-only action.

## Revision-addressed cache

`GET /api/runs/{run_id}/data` accepts an optional `rev` query value in the same
canonical decimal wire form as `data_revision`. When it is present, the server
compares it with the workspace-scoped run revision before selecting any
measurements. An invalid wire value returns `422 invalid_data_revision`. A valid value that is no
longer current returns `409` with detail code `run_data_revision_mismatch` and
the current canonical `current_data_revision`; it never returns current rows
under the old revision URL.

An exact revision response is authenticated, workspace-private content and may
be cached only in the user's private cache with a one-year freshness lifetime
and `immutable`. Unaddressed responses and revision-mismatch responses are
`private, no-store`. No run-data response is eligible for shared proxy caching.

Frontend run-data cache identity includes workspace, run, exact revision,
catalog, server release, selected metric codes, quality, inclusive time bounds,
and per-series point budget. A mutation installs the revision returned by its own transaction before
invalidating older keys. Same-origin tabs broadcast revision advances, and
focus/reconnect revalidates the small run-detail record so an external writer
cannot leave a tab permanently stale. Window reads keep the last successful
chart visible, debounce zoom changes, and abort superseded requests.

`GET /api/runs/{run_id}` answers `private, no-cache` with an opaque ETag for that run.
A client compares it only for equality. The ETag changes when any of these changes:

- the representation version (`RUN_DETAIL_REPRESENTATION`);
- the run's `data_revision` or `updated_at`;
- the scientific catalog fingerprint;
- the running server release;
- the `updated_at` of the run's organism.

A request whose `If-None-Match` equals the current ETag answers `304` with no body. The frontend keys
the run record by principal, workspace and run id only, and sends the cached ETag on
each read. A record read that returns an older `data_revision` than the cached one does
not replace it. A detail read can advance the current revision while reading entries remain
under their own keys. Explicit revision installation removes older reading entries.

## Quality display defaults amendment (2026-08-30)

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation. The
rules below are the run-data and comparison policy; the delivered field names,
enforcement sites and scope are in "Delivered quality semantics (2026-09-04)"
further down.

The `good` / `suspect` / `bad` vocabulary of
`docs/contracts/measurement-rw.md` is unchanged; this fixes which of those
values a default scientific read shows.

- A default plot read and a default reduction read **exclude** `bad`. Excluding
  it is the default, not an option the caller must remember to pass.
- `suspect` is included in a default read only where it is visibly
  distinguishable from `good` in the rendered result. A surface that cannot
  distinguish it excludes it rather than showing it as ordinary data.
- Quality filtering happens **before** downsampling. The exact sparse reduction
  above — the plottable count `N`, the pinned endpoints, the bucket boundaries,
  and the selected extrema — is computed over the quality-filtered rows only. A
  `bad` outlier must not be able to win a bucket's minimum or maximum and then be
  dropped, and it must not be counted in `original_point_count`.
- A diagnostic view that deliberately includes `bad` is explicit: the caller asks
  for it, the rendered result is labeled as including excluded-quality data, and
  it carries a **distinct cache identity** from the default read. Under the
  revision-addressed cache amendment above, the requested quality set is already
  part of frontend cache identity; a diagnostic read may never be served from, or
  populate, a default read's cache entry.

## Immutable response field ownership amendment (2026-08-30)

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation.

- Every field of a response addressed by, and cached under, a revision counter
  must name the counter that owns it. A field with no owning counter has no place
  in such a body.
- `data_revision` owns exactly the scientific and plot inputs enumerated in the
  run-data revision amendment above. It explicitly does **not** own `run_name` or
  descriptive `run_metadata`, which the same amendment already excludes from the
  counter's invalidation scope.
- Therefore `run_name` and descriptive `run_metadata` may not appear in a body
  served as immutable under `data_revision`. They are read from the
  short-lived, unaddressed run-detail record, which focus and reconnect already
  revalidate, so a rename cannot be pinned for a year behind an immutable
  revision URL.
- This is a general rule, not a two-field patch: any future field added to a
  revision-addressed response must either be owned by that revision counter or
  be moved out of the immutable body.

## Value-fidelity oracle amendment (2026-09-02)

[`fixtures/value-fidelity/`](fixtures/value-fidelity/) is the canonical
value-fidelity oracle from CSV source cells through raw, normalized, and curated
storage to run-data and comparison responses. Regeneration must run the committed
script through the real upload and ingestion pipeline against an explicitly
selected test database. A change to `expected.json` is permitted only when the
commit message cites the dated contract amendment that requires the new values.

## Retained-selection enforcement amendment (2026-09-02)

This amendment corrects the enforcement sites named by the per-variable min/max
downsampling amendment without changing the selection rules. It supersedes these
two enforcement-table lines:

> | Downsampler | `backend/tests/downsample_reference.py` (`downsample_series`) |
> Output is at most `max_points` real samples, sorted ascending, retaining the
> first, last, global minimum and global maximum; missing values are dropped,
> never interpolated. |
>
> | Backend endpoint | `backend/app/api/endpoints/runs.py`
> (`/runs/{run_id}/data`) | Applies `max_points` per variable through
> `downsample_series` and rebuilds `unified_time` from the kept timestamps. |

The production enforcement site for `max_points` on the run-data and comparison
paths is `decimate_series` (`backend/app/services/channel_decimation.py`), applied
to each series the channel reader returns. The run-summary sparkline applies it to
the run's one eligible series with `SPARKLINE_MAX_POINTS = 40`.

`backend/tests/downsample_reference.py` (`downsample_series`) is the independent
Python reference oracle for `decimate_series`. It lives under `backend/tests/`, so
it has no production caller.

`decimate_series` excludes NaN values but does not filter positive or negative
infinity. `downsample_series` follows that rule and treats an infinity as a numeric
extremum. Storage rejects infinite values and times through CHECK constraints before
a reader can receive them, so `backend/tests/test_downsample.py` runs the canonical
infinity fixture against the algorithm alone.

## Cadence and gap semantics amendment (2026-09-03)

Run-data variables and comparison series expose the sampling cadence and missing
observation spans computed by the shared channel reader. These are
scientific fields owned by `data_revision`; adding them does not change private,
immutable `?rev=N` response semantics.

For each filtered plottable run/public-variable series, the reader takes the
undecimated stored points in the source order above. It computes each
interval from a point's `time_hours` minus the preceding point's `time_hours` and sets
`median_interval_hours` to the continuous median of the strictly positive
intervals. The result is null when the series has fewer than two points or has no
positive interval. Duplicate timestamps remain distinct stored points but do not
contribute a zero interval to the median.

A gap exists only when a positive interval is strictly greater than four times
`median_interval_hours`. The response carries the gap on the stored point before
that interval. `RunDataVariable.gap_after` is a boolean array aligned with `times`
and `values`, in both `RunDataVariable` and `RunComparisonSeries`. Both series
types also carry their nullable `median_interval_hours`.

The retained-row selector protects both stored neighbors of every gap in addition
to the existing endpoints and bucket extrema. Protection is based on the
undecimated filtered series, so reduction cannot turn a missing-observation span
into an apparently continuous segment. Protected points are not interpolated or
synthetic and may make a response exceed the requested per-series `max_points`.
`downsampled` is true only when the final protected selection omits at least one
plottable stored point.

Clients keep `connectNulls: false`, insert a null chart datum immediately after a
point whose aligned flag is true, and shade the interval through the next stored
point with the muted chart token. A continuously sampled irregular series whose
intervals do not cross the strict four-times threshold has neither a break nor a
gap span.

Hover matching never interpolates. Each series prepares one base tolerance while
building its memoized panel specification: half `median_interval_hours`, or, when
downsampled, the greater of that value and half the selector bucket's time width.
The nearest observation is then found by a linear scan of the already sorted
points. The hovered panel naturally resolves its own snapped stored timestamp;
sibling rows independently apply their own tolerance. Outside tolerance a row
names the nearest observation time, leaves the value blank, and suppresses its
quality glyph.

For a nearest observation with an interval on both sides, if both adjacent
intervals exceed the prepared base tolerance, the effective tolerance is half the
smaller adjacent interval. This local rule lets a planned dense-to-sparse assay
schedule resolve within its sparse tail without allowing a global outage to make
unrelated observations appear current.

## Cadence and gap semantics correction (2026-09-04)

This correction replaces the neighbor-retention paragraph of the 2026-09-03
amendment. Retention is unchanged from the bounded-selection rules above:
endpoints plus bucket extrema, never more than the requested `max_points` rows.
No point is retained for being beside a gap, so a burst-cadence series cannot
enlarge its own response.

`gap_after[i]` is true when at least one stored interval between retained point
`i` and retained point `i + 1` is strictly greater than four times
`median_interval_hours`. Both the intervals and the median are read from the
undecimated stored series, so reduction can never hide a gap. The last retained
point of a series is never flagged: there is no following retained point, and a
gap after the final stored point is not observable.

The flag therefore names a pair of retained points, not a pair of stored points.
Clients break the line and shade the span between those two points; under
reduction the break is positioned to within one bucket of the stored hole, and
the exact hole boundaries are recovered by requesting the series undecimated.
`downsampled` keeps its meaning: true when the response omits at least one
plottable stored point.

## Run-origin response amendment (2026-09-03)

The run-data response carries `origin_ts_utc` and `origin_kind` from the same
workspace-scoped `Run` whose `data_revision` addresses the response. Both are
nullable and co-null. They are scientific plot inputs owned by
`data_revision`, so they are valid in a revision-addressed immutable body.

Curves use persisted `time_hours`. Absolute run events, process-phase bounds,
and timestamp-only samples are converted to elapsed hours against
`origin_ts_utc`, never against `run_start_ts_utc` from a separate response. A
relative phase or sample already carries elapsed hours in that same frame. If
the response origin is NULL, the frontend draws no absolute marker or band and
offers no absolute-clock projection. These rules implement the run-origin
delivery amendment in `docs/contracts/source-interpretation.md`.

`RunSummary` carries the same two fields, so the comparison views place each
run's event bands against that run's origin rather than its start boundary, and
draw no band for a run whose origin is NULL.

## Duplicate timestamp amendment (2026-09-04)

The exact-sparse-reduction rule above says duplicate timestamps are distinct
stored points and are not collapsed. That remains the read-path rule, and it now
applies to a narrower set of stored rows: `docs/contracts/source-interpretation.md`,
"Duplicate timestamp amendment (2026-09-04)", rejects a timestamp-shaped source
that repeats an instant for one metric, so the duplicates a response can carry
are repeated `Time (h)` readings, which are flagged `duplicate_timestamp` and
stored with `quality = suspect`.

`RunDataResponse.warnings` reports them. It carries at most one entry per code.
The `duplicate_timestamp` entry's `count` is the number of curated rows that were
flagged when the run's rows were validated, and its `detail` names at most twenty
of the duplicated groups as `{metric, time_hours, row_indexes}`. Both are read
from the summary each ingestion job records, for the completed job that produced
each data source's current generation; the response never aggregates over curated
measurements, so its cost does not grow with the run's row count. Curated rows
with no ingestion lineage carry no summary and contribute nothing.

The count is therefore independent of the request: the metric, quality, and
time-window filters and downsampling cannot hide a duplicate that the current
view does not happen to return. The field is always present: a run with no
duplicates returns an empty list.

## Delivered quality semantics (2026-09-04)

This amendment states the delivered form of the quality display defaults above.
It covers `GET /api/runs/{run_id}/data` and `POST /api/runs/compare`.

### Default and diagnostic reads

Both endpoints apply `("good", "suspect")` when the caller names no quality set.
That set is `DEFAULT_QUALITY_FILTER` in `backend/app/core/quality.py`, the same
constant a default analysis run applies, so a point a default analysis excludes
is not drawn on the default chart. An analysis run that names its own set is
unaffected; `AnalysisRun.quality_filter` records what it used.

A caller that names a set containing `bad` is asking for the diagnostic read; no
other behavior changes with it. An empty set is a malformed request on both
endpoints — `422 invalid_quality_filter`, never "every quality" and never a fallback to
the default.

`RunDataResponse.quality_filter` is the applied set in canonical vocabulary
order, so a client tells a default read from a diagnostic one without
re-deriving it from its own request. It is a valid field of a body served as
immutable under `data_revision` because it is not run state: a default read
pins `DEFAULT_QUALITY_FILTER` as it stood when the response was built, and
nothing a writer does to the run can change it. The constant is not owned by
`data_revision` either: a deploy that widens it changes what a request returns
with no revision advance. The server release is part of the immutable address
(see "Coherent scientific dataset amendment"), so after any deploy, including
one that widens the default or changes the response builder, the client
requests every read at a new address. The run-detail view
labels a read whose set contains `bad` as diagnostic and offers the toggle that
asks for one.

### Per-point quality

`RunDataVariable.qualities` is aligned with `times` and `values`, is always
present, and carries each retained point's own stored `quality`. No bucket
aggregation is defined or needed: quality is filtered before bucketing, so every
row that competes for a bucket's extrema already passes the filter and a
"worst quality in the bucket" rule would describe nothing.
`RunComparisonSeries.qualities` is the same array under the same name.

### Filtering before reduction is enforced

`read_channel_series` (`backend/app/services/channel_series.py`) applies the
quality selection to each series' points before `decimate_series`
(`backend/app/services/channel_decimation.py`) sees them. `original_point_count`,
the pinned endpoints, the bucket boundaries, the selected extrema,
`median_interval_hours` and `gap_after` are therefore computed over
quality-filtered points only, and a `bad` outlier can neither win a bucket nor
be counted.

### Cache identity

`runDataQueryKey` (`frontend/src/features/runs/lib/run-data-query.ts`) already
carries the requested quality string, so a diagnostic read is neither served
from nor written into a default read's entry.

### Enforcement (amended)

| Surface | Where | What it enforces |
| --- | --- | --- |
| Shared default | `backend/app/core/quality.py` (`DEFAULT_QUALITY_FILTER`) | One `("good", "suspect")` constant for run data and comparison. |
| Backend endpoints | `backend/app/api/endpoints/runs.py` (`get_run_data`, `compare_runs`) | Resolve the default through `normalize_quality_filter` and publish the applied set. |
| Series reader | `backend/app/services/channel_series.py` (`read_channel_series`) | Applies the quality selection to the points before counts, bucketing and extrema. |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | `qualities` pairs with `times`, `quality_filter` is non-empty, and no returned point carries a quality outside it. |
| Frontend types | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataResponse`, `RunDataVariable`) | Generated from the backend schema: both fields are required. The `qualities` length rule is the backend schema's alone. |
| Frontend mirror | `frontend/src/lib/quality.ts` (`DEFAULT_QUALITY_FILTER`, `DIAGNOSTIC_QUALITY_FILTER`) | The one client-side copy of the default set. The analysis controls and the run-data diagnostic query value both read it, so widening the server constant leaves exactly one file to follow. |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | Labels a diagnostic read and drives one selection into the panel chart, hover card and table sheet. |
| Flag markers | `frontend/src/components/charts/flagged-markers.ts` | One marker set for every plotting surface: a hollow circle for `suspect`, a hollow diamond for `bad`, and for a censored assay at its bound a hollow triangle that points down for `left` and up for `right`. The run panels, both overlays and the panel PNG draw it, so no surface shows a non-good point or a bound as ordinary data. |

### Run-list coverage

The quality visibility amendment below extends the shared default to
`summary_sparkline`, `summary_metric_aggregates` and the stored run duration.
Quality inventory counts retain every flag.

### Verification (amended)

```bash
cd backend && uv run pytest tests/test_run_data_quality_defaults.py \
  tests/test_retained_measurements_property.py
cd frontend && bun run typecheck
```

## Unresolved unit warning amendment (2026-09-04)

`RunDataResponse.warnings` carries a second code, `unit_unresolved`, under the
same one-entry-per-code rule. When ingestion accepts a file, normalization keeps
the reported symbols of its unresolved and incompatible readings. Curation excludes
those readings from the response. See [unit resolution](metric-identity.md#unit-resolution)
for the rules that apply before curation. The entry's `count` is the number of such
rows, and its `detail`
names each column as `{column_name, unit_symbol, row_count, reason}`, where
`reason` is `unresolved` or `incompatible`. One code carries both because they are
one thing to the reader: a column the plot does not show for a unit reason. Like the duplicate
entry it is read from the normalize summary of the completed job behind each data
source's current generation, so it costs one small read and is independent of the
request's filters.


## Scientific snapshot delivery (2026-09-05)

Run data and comparison use a dedicated `REPEATABLE READ, READ ONLY` transaction,
configured before its first statement and independent of authentication's session.
The same snapshot supplies revisions, retained measurements, warnings and alignment
inputs. A writer committing during response construction cannot change that body.
The function-scoped dependency closes the transaction after response construction,
before transmission. A requested revision absent from that snapshot returns the
existing private, no-store 409; otherwise the complete requested snapshot is valid.

The PostgreSQL regression suite commits a writer between revision and measurement
reads for run data and for comparisons with one or two advancing inputs. The
run-data race is a required passing test, with no expected-failure marker.
## Quality visibility amendment (2026-09-05)

Run data and comparison return `quality_exclusions`, one positive count per run,
metric, stored unit and excluded quality. Counts cover curated rows matching the
request's metric, time-window, phase and workspace filters before quality filtering
and numeric/time eligibility; they are not downsampled. An entirely excluded series
still has a count. Explicitly including every quality yields no exclusions.

Run-list headline values, sparklines and measurement-derived duration use the default
`good,suspect` policy. Quality inventory counts still include every flag so users can
see the excluded rows. Comparison's diagnostic control explicitly requests all
qualities, triggers a separate fetch and visibly warns that invalidated rows are
included in charts, tables, summaries and exports. Both plot surfaces expose the
per-series exclusion breakdown.

## Coherent scientific dataset amendment (2026-09-05)

The revision-addressed representation contains only scientific inputs and their
provenance. Run name, description, status, and run metadata (including the
ingestion incomplete flag) belong to the separately revalidated run detail.
They are not fields of `RunDataResponse`.

The immutable address consists of the run ID, `rev`, `catalog`, `release` and all
selection parameters. `release` is the server release, the `IMAGE_TAG` of the
running image, which the run detail record reports as `server_release` and
its ETag covers. A request whose `release` is not the running one returns the
same `409 run_data_revision_mismatch`, with the current revision and catalog
fingerprint, and the client then reads the run detail record again. A process
started with no `IMAGE_TAG` reports `server_release: null` and serves no
immutable response, because nothing names the code that built it.
`catalog` is a SHA-256 digest of the metric and unit catalog rows,
serialized in ID order with sorted object keys. It owns mutable catalog identity,
labels, symbols, canonical-unit availability, and conversion definitions. The
server computes this digest and validates both expected identities within the
same repeatable-read scientific snapshot used to assemble the response. A stale
identity returns `409` with the current run revision and catalog fingerprint.
Requests omitting `rev`, `catalog` or `release` use `private, no-store`.

| Response fields | Freshness owner |
| --- | --- |
| `run_id` | Addressed run identity |
| `data_revision`, origin, samples, events, phases, persisted assay provenance, completed-generation warnings | Run data revision |
| `metric_definitions`, catalog labels, symbols, metric identity, canonical availability | Catalog fingerprint together with persisted run inputs |
| Time grids, variables, reduction metadata | Run revision, catalog fingerprint, selection parameters |
| `quality_filter` | Selection parameters |

The exhaustive, nested field inventory is
`run-data-field-ownership.json`. A schema test requires every response object and
field to appear there; adding a field requires declaring its freshness owner.
Free-form metadata inside samples, assay results, and phases belongs to those
revision-owned records, never to the descriptive run resource.

The dataset includes up to 5,000 samples, 5,000 eligible assay results and 5,000
censored ones in stable UUID order, with exact total counts so truncation remains visible. Events and phases
are included in full with stable ordering. The client keeps or replaces this
entire dataset atomically, including during revision and selection changes.
Chart exports use the displayed dataset rather than independently reloading
companions.

Comparison callers may pin ordered `expected_revisions` entries containing
`run_id` and `expected_data_revision`, and `expected_catalog_fingerprint`.
The ordered map must match `run_ids`. The server validates all visible inputs
before scientific selection, returning `409` with the current ordered revision
map and catalog fingerprint on mismatch. Unpinned callers receive one current
snapshot; the interactive comparison always pins both identities. A response
includes the exact request, input revisions, catalog fingerprint, and a
SHA-256 fingerprint of these scientific inputs plus the representation version.
The client marks a displayed cohort stale on a selected-run broadcast, rechecks
on focus and reconnect, and rejects superseded requests even if cancellation is
ignored. Export provenance records the displayed input map and fingerprint.

This is representation version `scientific-dataset-v2`. Deployment must replace
old clients and invalidate pre-existing immutable browser/application caches:
old URLs did not include a catalog address or atomically versioned companions.
The new client query identity includes the catalog digest and never reuses those
old immutable addresses.

## Scientific preparation deadline amendment (2026-09-05)

The dedicated scientific snapshot limits each SQL statement to five seconds,
lock acquisition to 250 milliseconds, and the transaction's SQL/commit work to
the remainder of a ten-second preparation budget. The shared deadline is checked
before each statement and before the snapshot closes successfully, including when
Python response construction consumed the remaining allowance. These checks do
not preempt Python processing or bound connection checkout, network failure, or
rollback cleanup.

An exhausted budget or database lock timeout closes the snapshot and returns
`503 scientific_read_unavailable`, with `Retry-After: 1` and `private, no-store`.
No partial dataset is returned. Transaction-local settings and listeners are
removed before connection reuse. Existing revision/catalog assertions and the
`scientific-dataset-v2` representation remain unchanged.


## Acquisition series and prepared bundles amendment (2026-09-05)

Run-data requests require `series_representation=acquisition-v1`; missing or
unsupported values return `422`. The response echoes that component. It is part
of the immutable URL and client query identity alongside the existing
`scientific-dataset-v2` protocol, revision, catalog digest, and selection. The
client and server transition together, so no changed body is served at an older
immutable address.

A variable is one acquisition, stable metric ID and recorded metric version,
effective unit, method, basis, native acquisition origin, and selected coordinate
view. Its `descriptor` carries those values and the catalog fingerprint.
`series_id` hashes that descriptor with canonical JSON, excluding descriptive
instrument, channel, and technical-replicate labels. The persisted acquisition ID
and observation origins remain visible: a generated measurement UUID is never the
sole observation identity. `observation_origins` parallels the variable's point
vectors. Equal timestamps in different acquisitions remain separate series; all
retention, cadence, gaps, and quality exclusion counts use the full series key.

A metric whose returned series use different units gets a `unit_mismatch` warning.
The warning lists each affected metric and its units, including null for a series
with no unit. It counts their original points before reduction.

A channel row always names its acquisition and metric, so run data and
comparison report no `acquisition_unresolved` or `metric_identity_unresolved`
exclusion and no `metadata_incomplete`, `legacy_metric_identity` or
`missing_relative_time` warning. A point whose unit evidence does not admit it is
withheld with explicit `eligibility_exclusions`, before quality selection or
reduction. Source-unit
eligibility uses the generation-pinned evidence contract in
`scientific-unit-evidence.md`; current catalog defaults cannot repair historical
proof. Missing numeric values and quality remain separate decisions. Summary
headlines and sparklines reduce one eligible full series only. Zero or multiple
eligible series withhold the value and expose the series count and reason; they
never silently average independent instruments or technical replicates.

Scientific assay overlays include eligible independent observations under the
same metric, time, and quality selection, with acquisition descriptors and stable
observation origins. An assay linked to a measurement, or carrying a source-cell
origin in a timeseries acquisition, is a projection of that observation and is
excluded from the independent overlay. `assay_projection_count` reports those
aliases. Eligibility exclusions precede quality exclusions, and each has its own
counted response field. A censored assay (`metric-identity.md`) is an eligibility
exclusion, `result_censored`, when no acquisition or unit reason already withholds
it. `assay_result_total` counts eligible selected independent
assays before the existing 5,000-result limit. A censored assay withheld for
`result_censored` alone is returned on `assay_censored_results`, under the same
selection and with its descriptor and `censoring`, and `assay_censored_total` counts
those before the limit. It stays counted under `result_censored`; `assay_results` and
`assay_result_total` never hold it, so no reader of the eligible results reads a bound
as a number. The run panels and the overlay draw it at its bound with the censored
marker. Standalone assay reads retain projection provenance so callers can identify it.

Run bundle format 2 records `scientific-dataset-v2`, `acquisition-v1`, the run
revision, catalog fingerprint, and explicit selection in its manifest. Timeseries
and independent-assay CSV rows carry the full series descriptor, acquisition ID,
observation origin, and any ineligibility reason. Ineligible scientific values are
blank; assays additionally preserve their reported value and unit as provenance, and
`censoring` (`left`, `right` or empty) beside them.
The bundle selects full-resolution data with all three qualities and a
run-relative view. Assay aliases are counted in the manifest and never duplicated
in the independent-assay CSV.

`timeseries.csv` and the manifest's `metric_versions` read channel rows
(`backend/app/services/channel_fetch.py`) with the applied point overrides laid over
them (`measurement-rw.md`, "Point overrides"), so a curated quality or value is the
one exported; no row table is read. Each row is one stored point, eligible or not,
with its unit-ineligibility reason from the channel's evidence and reviews. An
unavailable point keeps its row, quality and NaN value. Rows are ordered by metric
code, acquisition, time, then data source, source row index and column. A channel row
always names its acquisition and metric, so `timeseries.csv` carries no
`acquisition_unresolved` or `metric_identity_unresolved` row and `metric_versions`
no null metric code.

The complete ZIP is prepared in a fresh repeatable-read scientific snapshot into
a private mode-0600 temporary file. Preparation permits at most 64 MiB cumulative
uncompressed member bytes, 64 MiB final ZIP bytes, and ten seconds of work, with
the existing five-second SQL and 250-millisecond lock limits. Channel rows are
fetched one metric at a time, other database rows in keyset batches of 1,000, and
retained source bytes are copied in
64-KiB chunks with deadline checks. Size overflow returns
`413 run_export_too_large`; deadline exhaustion returns
`503 scientific_read_unavailable`. No success body begins before preparation and
snapshot completion. Delivery uses `private, no-store`, holds no scientific
transaction, and removes the artifact on completion, failure, or disconnect.
Retained sources with a stored SHA-256 checksum must match their copied bytes;
a mismatch returns `503 source_checksum_mismatch`. Sources without a checksum are
explicitly marked `unverified_source`, because a stored path alone proves no
content identity.

## Bundle run-origin amendment (2026-09-21)

The bundle's `run.json` is the same `RunDetail` projection the run detail route
serves, built by one function, so it carries `origin_ts_utc`, `origin_kind`,
`organism` and `strain` with the values that route reports. The bundle's timeseries frame is
run-relative against that origin, and a member that omitted it would describe a
frame the same archive cannot reconstruct.

## Manual assay marker groups and series colours (2026-10-14)

A run's manual assay entries for one analyte that agree on metric, version, unit, basis,
catalogue fingerprint and coordinate frame are drawn as one marker group: one panel and one
legend entry (`assayPlotKey` in `frontend/src/lib/series-identity.ts`). Each entry records
its own method, so entries measured by different methods share the group. Each entry stays
its own acquisition and series. Every point keeps its acquisition id, observation origin,
sample name and method, and the hover card and overlay tooltip name the sample and method.
The group
draws independent points only; nothing is reduced or joined across entries. Entries with
no shared coordinate frame stay in separate groups.

Chips, panels, the panel export and the overlay take colours from one assignment,
`seriesColorSlots`: each plotted series takes its position in the run's panel order, and a
chip takes the colour of its metric's first series. The overlay lists every plotted series
or marker group in its legend.

## Run charts

The run's Data tab groups series by coordinate view in both Panels and Overlay.
Panels shows each selected series or manual assay marker group in its own panel.
Within each coordinate view, Overlay uses the first two unit groups in its series order,
one y-axis per group. The unit ID and symbol in the series descriptor identify the
group. Overlay names the remaining series, which are available in Panels.

## Unavailable observation amendment (2026-10-15)

A source can report an observation without a usable value. Raw and normalized
measurement rows record what the source reported in `value_condition`: `finite`,
`nan`, `pos_inf`, `neg_inf`, `blank` or `invalid_lexical`. Only a `finite` row
carries `value_numeric`, and the database refuses any other pairing. The condition
is a source fact kept apart from quality; validation and quality rules never change
it. The curated row of an unavailable observation stores PostgreSQL NaN, the
existing no-reading marker, so it is excluded from counts, buckets and extrema as
before and is reported with the other non-numeric rows.

Unavailable observations break continuity. The break is derived from the filtered
series before non-finite rows are dropped, so it does not depend on cadence: when
at least one unavailable observation of the same native series lies between
retained points `i` and `i + 1` in stored order, `gap_after[i]` is true and
`RunDataVariable.gap_reasons[i]` is `source_unavailable`. A cadence gap as defined
above keeps its own reason, `cadence`. When both apply to the same pair of retained
points, the reason is `source_unavailable`. `gap_reasons` is aligned with `times`
and is null exactly where `gap_after` is false. When unavailable observations
follow the last retained point, `RunDataVariable.terminal_gap_reason` is
`source_unavailable`; otherwise it is null.

Both are computed against the undecimated filtered series, so reduction keeps
them, and both read only the requested time range and quality set: an unavailable
observation outside the requested range changes nothing inside it.
`RunComparisonSeries.gap_after` carries the same breaks without the reasons.

The CSV producer still refuses a non-finite token as an input failure and still
drops an empty cell, so CSV uploads emit only `finite` rows. A producer that
reports unavailable values emits them as records with `value_numeric` null, the
source token in `value_raw` and the condition in `value_condition`.

A numeric method whose computation would cross a break declares its treatment:
it refuses to cross it, or it evaluates the supported segments separately and
reports their coverage. A method that only aggregates valid observations may
proceed under its exclusion policy and counts the unavailable observations it
excluded.

## Analysis runs (2026-11-15)

`GET /api/analysis-runs` and `GET /api/analysis-runs/{id}` return a stored analysis run
with every result it stored, whatever its method version or result types.

## Growth rate window (2026-11-16)

`GET /api/runs/{run_id}/growth-suggestion` suggests one exponential growth window on a
run and the log-linear rate of the chosen metric over it. The suggestion is computed on each read and nothing is
stored: no analysis run, no result, no job, no receipt, and the run's `data_revision`
does not move. It needs no capability and no pilot-catalogue plan. Nobody declared the
window; the run Analysis tab shows it as a suggestion.

**The search.** The search reads the finite, positive observations in time order.
Observations at the same time enter or leave a window together: a window runs from one
observation time to another and holds every observation at those times and between
them, which are the observations the evaluator includes over that interval. Two readings
at one time (`source-interpretation.md`, "Duplicate timestamp amendment") are therefore
both in a window or both out, and their row order changes nothing. For each start time
the candidate is the shortest such window holding at least `min(5, n)` observations
whose fitted log-linear change spans a doubling: `slope * (t_end - t_start) >= ln 2`. A
candidate qualifies with R² of at least 0.95. The chosen window is the qualifying
candidate with the largest slope and, among slopes within a relative 1e-9 of it, the
earliest. There is no minimum rate and no fallback: with no qualifying candidate, or
fewer than three positive observations, there is no window and no number.

**The search budget.** The search skips the ends of a start that a bound shows cannot
double, but the bound only prunes when the scatter of the log values is small (a
standard deviation below about 0.2). On a long noisy or oscillating series nearly every
pair of start and end is checked. The search therefore counts its window checks: each
window whose sums it reads is one check, so a bound, which reads two, is two. It stops
before it would make more than 2^25 (33,554,432) checks and returns no window, with the
outcome `search_budget_exceeded`, never `no_window`: a stopped search does not know
whether a qualifying window exists. The count depends on the observations only, never on
elapsed time. A clean exponential phase and plateau of 60,000 observations stays within
it; independent log noise of standard deviation 0.5 exceeds it from about 10,000
observations.

**The number.** The rate is `rate:v1` with `fit=log_linear`
(`scientific-specifications.md`) over the chosen window as one inclusive interval,
computed by the evaluator (`scientific_methods.evaluate`). The search only chooses the
interval; no other fit reaches the response. `rate` carries the evaluator's `outcome`
and `reason` unchanged, with `value`, `r_squared`, `n` and `standard_error`; the unit is
`1/h` and `doubling_time_hours` is `ln 2 / value`. The evaluator receives every point of
the series with its quality, so `accounting` counts the points of an unselected quality
as `quality_excluded` and the selected points outside the window as `outside_window`.
`search_nonpositive_excluded` is the number of selected finite observations the search
skipped because they are not positive. Values stay in the series' unit.

**Which series.** The series is chosen by metric identity (`metric-identity.md`,
"Quantity kind and species"), not by `analysis_role`. Without `metric_id`, the candidates
are the active metrics with `quantity_kind = concentration` and `species` `biomass` or
`viable_cells` that hold a number on the run. One candidate is used. `metric_id` names
any other metric that holds a number on the run; it is the only way to an unclassified
metric such as `od_600`. A series whose unit fails `log_chain_compatible`
(`scientific_rate_units.py`), such as °C or °F defined with an offset from kelvin, has
no log-linear rate: the read answers `log_unit_incompatible` before any search. The
points come from the channel reader ("Channel read boundary"), after point overrides,
and only eligible points count. The reader gives one
series per acquisition, metric version and unit. The suggestion never joins two series
and takes no acquisition parameter.

**Quality.** `quality` is the evaluator's selection: `good` (the default) or
`good,suspect`. It selects the points the search reads and the points the evaluator
includes.

**Outcomes.** A visible run always answers `200` with one `outcome`:

| `outcome` | Meaning | Carries |
| --- | --- | --- |
| `suggested` | A window was found | `metric`, `acquisition`, `unit`, `window`, `rate`, `accounting` |
| `no_window` | The series has no qualifying window | `metric` and, when one series holds a selected number, `acquisition` and `unit` |
| `search_budget_exceeded` | The search stopped at its budget, so whether a window exists is unknown | `metric`, `acquisition` and `unit` |
| `no_biomass_metric` | No candidate metric holds a number on the run | nothing |
| `metric_choice_required` | Several candidate metrics hold a number | `candidates`, one per metric |
| `series_choice_required` | Several series of the metric hold a selected number | `metric` and `candidates`, one per series with its `acquisition` and `unit` |
| `log_unit_incompatible` | The series' unit has an offset, so its logarithm has no meaning | `metric`, `acquisition` and `unit` |

`rate.value` is null when the evaluator returns no value over the window; `rate.outcome`
and `rate.reason` say why.

**The label.** The number is the log-linear rate of the chosen metric, not the growth
rate of the culture: in fed-batch a concentration's slope is the growth rate less
dilution by feed (0.20 1/h on concentration against 0.45 1/h on amount in one worked
case). The card labels it "Log-linear rate of <metric>" and the doubling time "Doubling
time of <metric>", and states that a concentration rate excludes dilution by feed.

**Refusals.** A run the caller cannot see is the generic `404 not_found`. A `metric_id`
that names no metric, or a metric with no number on the run, is `404 metric_not_found`.
Any other `quality`, including `bad`, and a malformed `metric_id` are
`422 invalid_growth_suggestion_request`. Delegated credentials are denied the route.

The response also carries `run_id`, the run's `data_revision`, the `quality` used and
the `evaluator_version`.

`make analysis-scoring` scores the rule against generator truth (`docs/analysis-scoring.md`);
the first holdout measurement is `docs/evidence/2026-11-15-analysis-scoring-holdout.md`.

## Unavailable observation quality amendment (2026-10-17)

The requested quality set selects plotted points only. Validation never judges an
unavailable observation, so its quality is the one it had when normalized; an
unavailable observation inside the requested time range breaks continuity whatever its
quality. A `source_unavailable` break between two `suspect` points therefore appears
when the read asks for `quality=suspect` and the unavailable row is `good`. Series
metadata counts only rows in the requested quality set.

## Stored run duration amendment (2026-10-22)

Each run stores one `duration_hours`, measured from 0 h. A run with an origin stores
the hours from `origin_ts_utc` to its latest timestamped measurement; it is null when
the run has no timestamped measurement. A run without an origin stores its largest
finite good or suspect `time_hours`, the default quality set above; it is null when
the run has no such row. A negative value is stored as null.

A run with an origin counts measurements of every quality, as its boundaries do. A run
without one counts good and suspect rows only. Both read the channel rows, the second
after point overrides. Declaring an origin on a relative run can
therefore change its duration: a run with rows at 20 h (good) and 60 h (invalid) stores
20 h before the origin is declared and 60 h after.

`refresh_run_temporal_boundaries` writes the value whenever it restates the
boundaries, and a curation action, including its reversal, refreshes it for every run
whose rows it changed. `GET /api/runs`, its `sort=duration_hours`, the
`POST /api/runs/compare` run summaries, the run detail response and the `run.json`
member of the run export bundle all read the stored value; no reader computes a
duration of its own.

## Curated value condition amendment (2026-10-24)

The curated `measurements` row carries `value_condition` as well, copied from its
normalized row when the pipeline promotes it. The database refuses a `finite` row
without a finite `value_numeric` and any other condition with one
(`chk_measurements_value_condition`, `chk_measurements_value_condition_numeric`).
The unavailable row keeps PostgreSQL NaN in `value_numeric`, so every reader that
drops NaN is unchanged; the retained-selection ineligibility of an unavailable
observation is read from the curated condition and no longer needs the normalized
row to decide it. A curated row is self-describing: nothing about its value has to
be recovered from its lineage.

Revision `run_slice_20261023_01` adds the column with the default `finite`, copies the
condition from lineage where it is not `finite`, marks a curated NaN without lineage
as `nan`, and adds the two checks; the upgrade refuses a database that holds a row the
checks would reject.
