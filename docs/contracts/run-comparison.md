# Run Comparison Contract

**Status:** Locked on 2026-05-13

This contract covers `POST /api/runs/compare`, the backend
`RunComparisonRequest` and `RunComparisonResponse` schemas, the frontend
`RunComparisonRequestSchema` and the `RunComparisonResponse` type generated from the
backend schema, and the fixtures in `docs/contracts/fixtures/`.

## Contract Summary

- The endpoint compares numeric channel readings and independent assay results for
  the selected runs.
- `run_ids` is required, deduplicated in request order, and capped at 12 runs.
- `metrics` is optional. When provided, values match joined `MeasurementType.code`;
  metadata `variable_name` is only a fallback for legacy rows that cannot be joined
  safely. When omitted, all returned numeric metrics are included. Entries are
  trimmed and deduplicated in first-occurrence order; a blank entry, including one
  beside nonblank entries, or an empty list is `422 invalid_metric_filter`, the
  same rule as [run data](run-data.md#request-parameters).
- `quality` is optional and uses the locked `good`, `suspect`, `bad` vocabulary.
- `event_anchor_kind` takes a code from the event-kind catalog. Under
  `alignment=relative` it selects an event of that kind in each run and returns
  `times` measured from the selected occurrence;
  under `alignment=absolute` the x-axis is `timestamps`, so the anchor rewrites nothing
  and the rules below do not apply, though a run missing it still warns.
  A channel series needs an absolute timestamp for every point. Assay points use the
  [sample placement rules](#assay-series). A run without the requested anchor emits
  `missing_anchor` in warn mode, and its entries in the returned `missing_series`
  carry that reason.
- `phase_filter` is optional. When provided, the endpoint filters channel readings and
  samples through persisted `ProcessPhase` intervals. Runs without the requested phase are retained as
  missing series and emit `missing_phase` warnings in warn mode.
- `requested_unit` is optional. The endpoint does not convert values; incompatible or
  unhandled requested units emit `unsafe_conversion` warnings.
- `compatibility_mode` defaults to `warn`. `strict` returns
  `422 {"code": "comparison_incompatible", "message": ..., "warnings": [...]}` when
  comparison compatibility warnings would otherwise be emitted; `warnings` lists them.
- Returned `series` entries are sparse per run and metric. Each series carries
  `observation_origins` in the [run-data encoding](run-data.md) and equal-length
  `times`, `values`, `qualities` and `gap_after` columns. It also carries `timestamps`, the
  persisted `ts_utc` of each point or null, and `source_time_hours`, its original
  elapsed coordinate before alignment. Index `i` of every column is the same point.
- Each series names the one coordinate frame all of its points are in: `frame` is
  `anchor_relative`, `run_relative`, or `absolute`. In Compare, `anchor_event_type`
  carries the selected kind code whenever an anchor was applied.
- `alignment.x_field` names the column a client plots on x: `times` for
  `alignment=relative`, `timestamps` for `alignment=absolute`. Channel series need
  timestamps supplied by the channel reader for clock alignment.
- `max_points_per_series` applies independently to each series. Downsampled
  series include `downsampled: true` and a warning.
- `missing_series` lists requested or discovered run/metric pairs the response does not
  plot. Its `reason` is a closed contract value: `no_numeric_measurements`,
  `missing_anchor`, `missing_absolute_timestamps`, `missing_relative_time`, or
  `ineligible_observations`.
- Warning payloads use the canonical `AnalysisWarning` shape from the audit snapshot
  module: `code`, `message`, and structured `detail`.
- Warning order is not contractual.
- Warning codes are closed contract values: `unit_mismatch`, `basis_mismatch`,
  `method_mismatch`, `missing_anchor`, `missing_phase`, `unsafe_conversion`,
  `series_downsampled`, `missing_absolute_timestamps`, `missing_relative_time`,
  `non_numeric_skipped`, `legacy_metric_identity`, `metadata_incomplete`, and
  `no_curated_measurements`.
- `unit_mismatch` means the observed runs disagree with each other for a metric.
  `unsafe_conversion` means `requested_unit` cannot be honored automatically,
  including when no observed unit was recorded.
- Automatic unit conversion, interpolation, statistical tests, and claims of scientific
  comparability remain outside this endpoint's scope.

## Request Shape

```json
{
  "run_ids": [
    "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
  ],
  "metrics": ["OD600", "pH"],
  "alignment": "relative",
  "max_points_per_series": 1000,
  "quality": ["good", "suspect"],
  "event_anchor_kind": "induction",
  "occurrence": "first",
  "phase_filter": "production",
  "requested_unit": "g/L",
  "compatibility_mode": "warn"
}
```

## Response Shape

The response echoes the normalized request, includes ordered run summaries, lists
available metrics from channel and assay acquisitions, and returns sparse `series` and
`assay_series` plus non-fatal `warnings`. One channel series,
without its descriptor and identifiers:

```json
{
  "run_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "variable_name": "od_600",
  "variable_display_name": "OD600",
  "unit": "OD",
  "observation_origins": {
    "kind": "source_cell",
    "data_source_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    "column_name": "OD600",
    "row_steps": [3, 1]
  },
  "times": [0.0, 0.5],
  "source_time_hours": [0.0, 0.5],
  "timestamps": ["2025-11-02T08:00:00Z", null],
  "values": [0.12, 0.15],
  "qualities": ["good", "suspect"],
  "summary": {"last": 0.15, "min": 0.12, "max": 0.15, "mean": 0.135, "last_tie_count": 1},
  "median_interval_hours": 0.5,
  "gap_after": [false, false],
  "original_point_count": 2,
  "downsampled": false,
  "frame": "run_relative",
  "anchor_event_type": null
}
```

`assay_series` is omitted when empty. Each entry carries a descriptor, series ID and
acquisition ID. One entry, with those three fields omitted:

```json
{
  "run_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "variable_name": "glucose",
  "variable_display_name": "Glucose",
  "unit": "g/L",
  "sample_ids": ["cccccccc-cccc-cccc-cccc-cccccccccccc"],
  "sample_codes": ["S-12"],
  "sample_names": ["12 h sample"],
  "observation_origins": [
    {
      "kind": "assay_result",
      "data_source_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
      "sample_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
      "measurement_type_id": "dddddddd-dddd-dddd-dddd-dddddddddddd"
    }
  ],
  "times": [12.0],
  "source_time_hours": [12.0],
  "timestamps": [null],
  "values": [2.0],
  "qualities": ["good"],
  "summary": {"last": 2.0, "min": 2.0, "max": 2.0, "mean": 2.0, "last_tie_count": 1},
  "median_interval_hours": null,
  "original_point_count": 1,
  "downsampled": false,
  "frame": "run_relative",
  "anchor_event_type": null
}
```

The visual artifact in
[`fixtures/run-comparison-ui-screenshot.png`](fixtures/run-comparison-ui-screenshot.png)
was captured from `/analytics/compare` against a local mock API.

## Treatments

`GET /api/experiments/{experiment_id}/treatments` lists comparison groups for the
experiment's home and current reference runs. The workspace viewer role and the delegated
`experiments:read` scope can read it. An experiment outside the selected workspace returns
`404 {"detail": {"code": "not_found"}}`.

The page carries `treatments`, `total`, `limit`, and `offset`. `limit` defaults to 50
and accepts 1 through 200. `total` counts entries across all pages. Each entry carries
an opaque `id`, a `label`, a `kind`, `factor_values`, and `run_ids`. Runs are ordered by
planned unit position, then reference position, then run ID, with absent positions
last. An entry takes the position of its first run. Pagination keeps each entry whole.

- `planned` pools home runs with open bindings and equal planned values for every active
  factor. It compares unsuperseded assignments by factor ID, value and measurement unit,
  with exact decimal equality. It pools across factor versions, blocks and replicate
  groups. The ID is stable across selections of member runs and changes to factor order.
  The label joins current factor names, assigned values and available unit symbols in
  factor position order with ` · `.
- `incomplete_planned_values` identifies a bound run that lacks one or more active factor
  values or has no active planned values at all.
- `retired_unit` identifies a home run whose latest binding was to a unit now retired.
- `no_binding` identifies a home run without an open binding or a latest retired unit.
- `reference_run` identifies a current reference. Its home design is outside this read.

Each of the last four kinds has one run, labeled with the run's name. The incomplete
and retired entries include their available current planned values. Every factor value
includes the stable factor ID, pinned version ID and name, canonical decimal text or a
categorical value, unit ID and symbol when present, and the dimensionless flag. A planned
entry reports the assignment metadata of its first run.

When the grouping service receives a run selection, it accepts home runs and current
references of the experiment. A visible selected run outside that cohort returns
`422 comparison_treatment_experiments`.

## Verification

Use these checks from the documented working directory:

```bash
cd backend && uv run pytest tests/test_runs_api.py
# Needs both test DSNs; see AGENTS.md.
cd backend && uv run pytest tests/test_run_comparison_frames.py
cd frontend && bun run typecheck
cd frontend && bun run test:run -- src/lib/validation/__tests__/runs.schema.test.ts
cd frontend && bun run test:run -- src/lib/api/endpoints/__tests__/runs.test.ts
cd frontend && bun run test:run -- src/features/comparison/__tests__/compare-view.test.tsx
```

Broader PR validation should also run the repository's backend and frontend check
commands before merge.

## Amendment — 2026-08-23: `no_curated_measurements`

The warning vocabulary gains one code:

- `no_curated_measurements` — emitted once per compared run whose channel rows
  (`measurement_channels`) hold **no** points at all, independent of the request's
  metric, quality, phase, or anchor filters. `detail` carries `run_id` and
  `unresolved_mapping_count`, the number of that run's `metric_mappings` rows with
  a null `measurement_type_id`, so the reader is pointed at mapping review. Compare
  labels this warning “Run has no time-series measurements”.

It is a diagnostic about the data a run holds, not a compatibility conflict between
runs, so it is **not** part of the `compatibility_mode: strict` rejection set and is
computed after the strict gate. Clients must treat the warning list as open-ended
and render an unknown code without failing.

## Amendment — 2026-08-29: ordered input revisions

Every successful comparison response exposes top-level `input_revisions` as a
transparent ordered list of objects shaped as follows:

```json
{
  "run_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "data_revision": "2"
}
```

The list follows validated `request.run_ids` order and is never sorted.
Workspace-enforced requests reject duplicate run IDs before a comparison
identity exists. Dormant legacy-disabled requests retain their existing
order-preserving deduplication, removing only later occurrences. Each revision
is the canonical decimal string defined by the run-data contract. The value for
a run is read from the same already-required workspace-scoped `Run` query used
to authorize and build the comparison, with no child scan or separate freshness
query. It must equal `data_revision` on that run's emitted summary in the same
response.

The comparison input identity is exactly the accepted ordered sequence of
`(run_id, data_revision)` pairs. Repeating a request with the same accepted
ordered pairs produces the same identity. Changing any input revision changes
the identity, and changing run order changes the identity even when the same
runs and revisions are present. There is no separate opaque hash competing with
this sequence.

Workspace visibility is resolved for the entire validated run selection before
`input_revisions` is emitted. An unknown, inactive, archived, quarantined, or
non-member workspace, or a hidden or mixed-workspace run selection, produces the
existing generic `404`; the response reveals neither a partial pair list nor a
hidden run's revision. The workspace-status terms do not describe run status,
and this amendment introduces no run-status filter.

## Amendment — 2026-08-30: single coordinate frame per aligned series

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation. These
rules replace the per-point fallback that once let one event-anchored series carry
both anchor-relative and run-relative hours; the fields that carry them are named in
the delivery amendment below.

- An aligned series has exactly one coordinate frame. Every point in it is
  expressed in the same frame — anchor-relative, run-relative, or absolute — and
  the series states which frame that is.
- Per-point fallback across frames is forbidden. A point that cannot be expressed
  in the series' frame is not silently re-expressed in another frame and plotted
  on the same axis; two frames never share one axis under one series identity.
  This is the comparison-side application of the series-identity rule in
  `docs/contracts/metric-identity.md`, where the coordinate frame is part of the
  series key.
- A run or series that cannot be transformed to the requested anchor is
  **excluded** from the aligned result, with a structured, machine-readable
  reason identifying the run, the series, and why the transform was impossible —
  a missing anchor, or points with no usable absolute timestamp. Exclusion
  with a stated reason replaces silent retention in a different frame.
- The reason is carried in the existing `missing_series` and `AnalysisWarning`
  vocabulary of this contract rather than a new parallel channel. Warning codes
  remain closed contract values; clients continue to treat the warning list as
  open-ended and render an unknown code without failing.

## Amendment — 2026-09-04: default quality set

A request that omits `quality` is served with `("good", "suspect")`, the shared
`DEFAULT_QUALITY_FILTER`; naming a set that includes `bad` is the explicit
diagnostic request, and `"quality": []` is a `422` rather than an unfiltered
read. `RunComparisonResponse.quality_filter` is the applied set in canonical
vocabulary order, always present: the echoed `request.quality` is `null` on a
default read, so it is not what a client reads to tell a default read from a
diagnostic one. See "Quality selection" in
`docs/contracts/run-data.md`.

## Amendment — 2026-09-04: delivered single-frame alignment

The 2026-08-30 rules ship in these fields, and this section states the transform
they are computed with.

- `RunComparisonSeries.frame` is a closed value: `anchor_relative` when
  `times` is measured from a selected event anchor, `run_relative` when it is
  the persisted run-relative value, `absolute` when `alignment=absolute` positions
  the series on `timestamps`. `anchor_event_type` carries the anchor kind code
  when the frame is `anchor_relative`.
- With an event anchor, every channel point transforms from its own instant:
  `times[i] = (ts_utc - anchor_ts_utc) / 3600`. A point with no `ts_utc` is not
  placed on that axis by any other route, and the series holding it is excluded
  whole. The channel reader supplies the instants. Declaring a run origin through
  `PATCH /api/runs/{run_id}` projects the run's relative-frame rows onto it and
  persists their `ts_utc`, per the run-origin delivery amendment in
  `docs/contracts/source-interpretation.md`; rows that stay NULL after that are
  rows no origin can place, and they keep the source file's own frame.
- A run excluded from alignment keeps its run summary and `input_revisions` entry.
- `missing_absolute_timestamps` and `missing_relative_time` are in the
  `compatibility_mode: strict` rejection
  set, alongside `unit_mismatch`, `basis_mismatch`, `method_mismatch`,
  `missing_anchor`, `missing_phase`, and `unsafe_conversion`.
- Clock alignment excludes a series when any of its points lacks an absolute timestamp.
- The anchor transform applies under `alignment=relative` only.
  An absolute request positions points on their timestamps,
  where an anchor has no axis to rewrite; applying one there would drop a series the
  clock axis can still place. Such a request still resolves the anchor and still
  emits `missing_anchor` for a run that lacks it.
- `missing_anchor` is a run-level warning and carries no `variable_name`, because the
  anchor is a property of the run; the `missing_series` entries name the metrics it
  cost. `missing_absolute_timestamps` is per series and carries both.

## Pinned scientific inputs and freshness

A comparison response includes the normalized request, `input_revisions`,
`catalog_fingerprint` and `fingerprint`. The ordered input revisions identify the runs.
The fingerprint is the SHA-256 of the canonical JSON containing the protocol
`scientific-dataset-v2`, the series representation, the normalized request without
its pins, the ordered input revisions and the catalog fingerprint.

The catalog pin is the [Run Data cache pin](run-data.md#revision-addressed-cache)
reported by run detail. Activating a different pilot plan changes the catalog pin and
the comparison fingerprint. Series descriptors use the catalog row fingerprint
shared by Run Data, comparison and export.

The optional `expected_revisions` gives a `run_id` and `expected_data_revision` for
each run. The schema requires the same order as `run_ids`. The optional
`expected_catalog_fingerprint` names the expected catalog. The server checks any
supplied pins before selecting points. A mismatch returns
`409 comparison_revision_mismatch` with `current_revisions` and
`current_catalog_fingerprint`. A request without pins reads the current snapshot.

The interactive comparison always pins both inputs and discards superseded responses,
even when an abort fails. A broadcast revision change marks a displayed comparison
stale if it includes the changed run. The client revalidates on focus and reconnect.
The client retries a discovery race once with a new identity. Repeated change stays
visibly stale and requires refresh.

Event bands come from the comparison response's per-run `events` map, read in
the same transaction as its curves. Metric classification used to render offline
points belongs to the response's catalog snapshot. A live catalog query cannot change how an already-returned
cohort is plotted. CSV exports contain a `fermplot_provenance` record, PNG exports
embed the map and fingerprints in an uncompressed PNG `iTXt` record, and copied
links carry the same identity in `snapshot`. A shared snapshot that is no longer
current reports that fact; explicit refresh loads current inputs. There is no
historical-data store behind revision-addressed reads.


## Acquisition-preserving comparison amendment (2026-09-05)

Comparison requests require the literal `series_representation: acquisition-v2`.
Missing or unsupported components return `422`; the response echoes it and the
comparison fingerprint includes it. The existing `scientific-dataset-v2`, ordered
input revisions, catalog fingerprint, stale-input errors, and cache policy remain
in force. This component must ship atomically with the matching run-data client
adapter described in `run-data.md`. Opening a shared link requests the current
representation and displays the usual notice if its saved fingerprint differs.

Each returned series is keyed by its full acquisition descriptor: acquisition,
stable metric and version, effective unit, method, basis, native acquisition
origin, catalog fingerprint, and selected view. Every point carries its stable
observation origin in `observation_origins`. Coincident points in separate acquisitions cannot collapse
into one curve. Quality exclusions carry the same descriptor; identity and
source-unit exclusions are counted separately before quality or numeric
selection. `missing_series` may contain several descriptors for a run/metric,
and the closed missing-reason vocabulary adds `ineligible_observations`.

An event-relative view records the actual selected event ID, type, and instant.
Channel points transform from the channel reader's timestamps. Assay points use
the [sample placement rules](#assay-series). Clock and event alignment exclude an
entire series when any selected numeric point lacks the required timestamp, even
if reduction would omit that point. Each acquisition is evaluated separately.
Negative aligned times are valid. Native acquisition origin remains unchanged by
either display transform.

A series with a source-relative native origin can carry `source_display_name` beside
its descriptor. Compare reads the uploaded filename and appends the saved worksheet
name for a workbook source. The display name is optional and independent of the
series ID and comparison fingerprint.

## Amendment — 2026-10-11: the demo account takes a preparation slot

`POST /api/runs/compare` called by the demo account holds one slot of the shared
interactive preparation allowance (`docs/contracts/scientific-queries.md`, amendment of
2026-10-11) and answers `429` with the admission's detail once that allowance is spent.
Other callers take no slot.

## Selecting an event anchor

`event_anchor_kind` matches the recorded `event_kind` exactly. A code absent from the
catalog returns `422 invalid_event_anchor_kind`. When a relative request omits
`event_anchor_kind`, Compare uses inoculation if any selected metric has the catalog's
`biomass` analysis role. This includes optical density, dry cell weight, and viable cell
density. Without a metric filter, Compare checks the metrics with plottable channel points. The
cohort uses one coordinate frame. A non-growth selection or an explicit
`event_anchor_kind: null` uses run-relative elapsed time.

`occurrence` selects `first` through `tenth`, a one-based integer from 11 onward, or
`last`. The default is `first`. Within each run, Compare orders events by UTC time
with null timestamps last and breaks ties by ascending event ID. If the selected
occurrence is absent or lacks a timestamp, the run emits `missing_anchor`.

An event-relative response includes `event_alignment` with rule `event_kind_occurrence`,
the effective `event_kind` and `occurrence`, a chart `label`, and one resolution per
run in request order. For each selected event the resolution gives its ID, timestamp,
and label. The label uses the catalog label by itself for a single event and prefixes
an ordinal when the kind repeats, for example “Second feed”. The chart uses the ordinal
if the kind repeats in any compared run. `anchor_origin` and `occurrence_origin` say
`request` for a caller's selection or give the registered default rule and its facts.

Compare lists catalog labels for the recorded kinds and offers an occurrence control
when the selected kind repeats. Runs without a timed match show “No anchor”.

`POST /api/runs/compare` rejects the source-label field `event_anchor` and names
`event_anchor_kind` in the validation error. Existing saved timeseries selections
replay their `SeriesQuery.event_anchor` against the source label, both trimmed of
whitespace (spaces, tabs, line breaks, form feeds) and lower-cased, using
`earliest_timed_event`. That rule orders equal times by creation time and then event ID.
Compare saves new anchored selections using the effective kind and occurrence.

Compare CSVs include the observation timestamp and source elapsed hours beside
the aligned coordinate. Wide CSVs have a timestamp and source elapsed column for
each series since a shared aligned hour can represent a different instant in
each run. Long CSVs include the two columns on each observation row.

## Off-gas series

The **Off-gas series** picker overlays one derived quantity across the selected runs
on an elapsed-hour axis. Compare reads each run's [gas series](run-data.md#off-gas-rates)
and plots the values in the units the series carries. A refused read appears under
**No series** with the run name and the refusal message. Saved evidence uses observation
channels.

## Cohort summary readings

Every summary column uses only `good` and `suspect` observations with finite values.
Each returned series carries a `summary` computed from every eligible reading in the
requested window before the point limit is applied. The summary contains `min`, `max`,
the arithmetic reading `mean`, and `last` at the latest native elapsed time.
The mean uses the [run-list summation rule](run-data.md#run-list-readers).
`last_tie_count` counts eligible readings at that latest time. When more than one reading
shares it, `last` is null and the final column shows "N tied", following `last:v1`.
`summary` is null when the series has no eligible numeric readings.

Assay series use the same summary rules. If any sample has no native elapsed time,
the latest sample is determined in the comparison frame. A run and metric with both a
channel series and an assay series has multiple series, so its summary columns withhold
the value.

The "at t" column uses eligible full-resolution observations in the series' hour frame.
Event alignment measures hours from the anchor. Clock alignment measures hours from the run origin.
Independent assays use the sample collection time and the run-data assay eligibility rules.
Compare retains acquisition and unit identity. A run and metric with multiple series yields no value.
The chart's metric filter leaves the column's observations and series identities unchanged.

Compare and [`event_value:v1`](scientific-specifications.md#methods) use the same nearest rule.
Both compare exact distances between binary64 times and include observations exactly on the
tolerance boundary. Compare allows up to 1 h for measurement readings and 4 h for independent
assays.

The column header and URL retain the fractional requested hour. The cell shows the nearest
observation hour and its distance to two decimals. A unique observation beyond the limit yields
"Unavailable" and retains both details. Equal nearest distances yield "N tied" and show the shared
distance, including outside tolerance. Compare never interpolates.

`at_times` accepts up to 32 columns with finite requested hours from −1,000,000 to 1,000,000.
Metric codes cannot contain control characters. `at_time_results` returns one cell
per requested hour, metric, and run. The columns share the chart's input revisions, catalog,
and alignment. They leave the chart fingerprint unchanged.

## Assay series

`assay_series` contains canonical numeric results from assay acquisitions. An offline
metric recorded in a time-series acquisition remains a channel series. Assay selection
uses the same eligibility and quality filters as [run data](run-data.md#assay-results-in-the-response).
Censored results count as `result_censored` exclusions. A requested phase filters
samples by the phase bounds on every recorded clock.

The collection instant is the stored timestamp when present. An hours-only sample
uses its stored hours measured from the run origin, whether declared or derived.
Hours outside the timestamp range have no collection instant.

| Frame | Coordinate | Reason when a point cannot be placed |
| --- | --- | --- |
| `run_relative` | Stored sample hours, or collection instant measured from the run origin | `missing_relative_time` |
| `anchor_relative` | Collection instant measured from the selected timed anchor | `missing_anchor` or `missing_absolute_timestamps` |
| `absolute` | Collection instant in `timestamps`. `times` carries run hours when available. | `missing_absolute_timestamps` |

If any selected numeric sample cannot be placed, Compare excludes the whole series.
`missing_series` identifies the acquisition and reason. The corresponding warning
reports the number of unplaced samples for a series with missing coordinates.

The point columns carry the sample ID, code, optional name, and stored observation
origin. `source_time_hours` is the stored sample coordinate. Points are ordered by
the plotted coordinate and then sample ID. Each assay series follows
`max_points_per_series` using the same reduction as a channel series.

## Cohort summary metric selection

The metric picker and presets use `metrics`, which includes admitted numeric assay metrics
and their canonical units and run IDs. Add column offers every aggregation for metrics in
the current plot selection. A configured chart column stays in the
table when its metric leaves the plot selection. Its cells read "not plotted" until the
reader selects the metric again.
