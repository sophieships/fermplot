# Run Data Contract

**Status:** Locked on 2026-05-08

This contract covers `GET /api/runs/{run_id}/data`, the backend `RunDataResponse`
schema, the frontend `RunDataResponseSchema`, and the run time-series chart.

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
| Frontend validation | `frontend/src/lib/validation/runs.schema.ts` | The same invariants re-checked on arrival, through `superRefine` on the variable and response schemas. |
| Frontend API params | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataParams`) | Advertises `max_points` and `quality` only -- the two parameters the endpoint accepts. |
| Chart rendering | `frontend/src/components/charts/run-time-series-options.ts` | Pairs `variable.times[index]` with `variable.values[index]`, never with `unified_time[index]`. Consumed by `run-time-series-chart.tsx`. |

## Verification

Use these checks from the documented working directories:

```bash
cd backend && uv run pytest tests/test_runs_api.py
cd frontend && bun run test:run src/lib/validation/__tests__/runs.schema.test.ts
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
  (`backend/app/services/downsample.py`). The series is split into equal-count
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
- `GET /api/data/{file_id}/interpolated` is removed. It was the only endpoint
  that fabricated values between samples, it had no caller, and its behaviour
  contradicted the no-interpolation rule above.

### Enforcement (amended)

| Surface | Where | What it enforces |
| --- | --- | --- |
| Downsampler | `backend/app/services/downsample.py` (`downsample_series`) | Output is at most `max_points` real samples, sorted ascending, retaining the first, last, global minimum and global maximum; missing values are dropped, never interpolated. |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | Adds `original_point_count` >= returned points, `downsampled` consistent with those counts, and `downsample_method` set when and only when the response is downsampled — on top of the length, ordering and `unified_time` membership rules above. |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`/runs/{run_id}/data`) | Applies `max_points` per variable through `downsample_series` and rebuilds `unified_time` from the kept timestamps. |
| Frontend validation | `frontend/src/lib/validation/runs.schema.ts` | Accepts the new fields as optional, so a response predating this amendment still parses. |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | Shows a notice with the returned and original counts when and only when `downsampled` is true. |

### Verification (amended)

```bash
cd backend && uv run pytest tests/test_downsample.py tests/test_runs_api.py
cd frontend && bun run test:run src/lib/validation/__tests__/runs.schema.test.ts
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
  occurrence makes the whole request malformed and returns `422`, including a
  blank mixed with nonblank values. Nonblank selectors are exact,
  case-sensitive public metric identifiers. Identical trimmed selectors are
  deduplicated in first-occurrence order. An unknown nonblank selector is valid,
  not a validation error; it simply matches no series. Known and unknown
  selectors may be mixed, and the known matches are still returned.
  First-occurrence order governs selector normalization only; it does not
  reorder `variables`, which retain the endpoint's existing deterministic
  public-variable ordering.
- A supplied time bound must parse as a finite number. Malformed values, NaN,
  positive infinity, and negative infinity return `422`. Bounds are inclusive:
  `start_hours <= time_hours <= end_hours`, so equal bounds and duplicate points
  on either boundary are valid. `start_hours > end_hours` returns `422`.
- Existing `max_points` and `quality` defaults and validation remain unchanged.
  Metric, quality, and time-window filters apply before counting or reduction.

### Exact sparse reduction

Reduction is independent for each run and public variable. It preserves only
real stored sparse measurements: it never interpolates, averages, resamples, or
creates a synthetic point. NULL and PostgreSQL NaN numeric values are excluded
before the plottable-point count, endpoint selection, bucketing, and extrema
selection. A selected run-detail variable with no plottable rows after all
filters is omitted.

For one filtered plottable series, sort source rows by
`time_hours ASC, measurement_id ASC`; duplicate timestamps are distinct stored
points and are not collapsed. Let `N` be the resulting row count and `M` the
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
4. Union the pinned and selected measurement IDs, then emit every selected row
   exactly once in source order. If a bucket's minimum and maximum are the same
   measurement, it is emitted once.

The first and last plottable points therefore always survive reduction. An odd
`M` intentionally has no one-point bucket: the result may contain at most
`M - 1` points. PostgreSQL `ntile()` is not an equivalent boundary rule and must
not replace this floor arithmetic unless identical selected IDs are proven for
every series shape.

`original_point_count` is the filtered plottable `N`, before reduction.
Per-variable `downsampled`, response-level `downsampled`, and
`downsample_method` retain their existing meanings: a variable is downsampled
when `N > M`, the response is downsampled when any returned variable is, and the
method is `"minmax"` exactly for a downsampled response and `null` otherwise.

[`fixtures/run-data-bounded-selection.json`](fixtures/run-data-bounded-selection.json)
is the canonical input/expected-ID oracle for these rules. PostgreSQL retained-
ID tests and any non-SQL algorithm conformance tests must consume its insertion-
ordered rows and expected IDs directly; a separate test-only expected-ID table
is not permitted. The fixture covers floor boundaries, odd-budget underfill,
equal extrema, reverse-inserted duplicate timestamps, NULL/NaN exclusion, and
post-filter counts.

### Pre-hydration query boundary

The run-detail path and the comparison measurement path use one shared retained-
measurement selection seam. Before any `Measurement` ORM entity is hydrated,
PostgreSQL must apply resolved-workspace ownership, run, public metric identity,
quality, applicable time-window, and comparison phase predicates; exclude NULL
and NaN numeric values; compute the per-run/per-variable counts, exact buckets,
and deterministic extrema; and select the retained `Measurement.id` values.
Metric identity keeps the current joined `MeasurementType` semantics and legacy
metadata fallback rather than silently discarding legacy rows.

The application may hydrate only retained measurement entities plus aggregate,
count, warning, and metadata rows whose transferred cardinality is bounded by
the requested runs and public series. PostgreSQL may scan filtered rows to
compute these results, but database-to-application transfer and ORM construction
must not grow with the full matching measurement set. This boundary applies
literally to both endpoints: no compatibility shim, alternate backend path,
feature gate, retry, or SQL-failure fallback may fetch all matching
`Measurement` entities and reduce them in Python. A bounded-query failure fails
the request explicitly.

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
