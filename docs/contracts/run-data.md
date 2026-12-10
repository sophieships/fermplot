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
- **Comparison alignment, assays, and treatments:** comparison returns sparse `series`, `assay_series`, and non-fatal `warnings`, aligning series to elapsed start, absolute clock time, or an anchor event (`event_anchor_kind` + `occurrence`, defaulting to inoculation for growth metrics via `growth_anchor_inoculation:v1`). Each aligned series carries a single coordinate frame (`frame`, `anchor_event_type`). `GET /api/experiments/{experiment_id}/treatments` paginates comparison groups (`planned`, `incomplete_planned_values`, `retired_unit`, `no_binding`, `reference_run`) over the experiment's home and current reference runs, pooling `planned` home runs with open bindings and exact decimal factor equality across blocks and replicate groups (out-of-cohort selections return `422 comparison_treatment_experiments`).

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
- **Shared preparation admission:** interactive queries, response previews, template preparations, and demo-account compares/exports share database-backed slots (`60/min` and `2` concurrent per principal; `300/min` and `8` concurrent per workspace; `30 s` expiry; `429` on exhaustion). Slots are acquired and released in short transactions outside the read snapshot.

## Growth window suggestion and run export

- **Growth suggestion (`GET /api/runs/{run_id}/growth-suggestion`):** read-only ephemeral estimate of an exponential biomass window and log-linear rate; stores no analysis run or receipt. When multiple biomass metrics qualify and `metric_id` is omitted, returns `metric_choice_required`.
- **Run export (`GET /api/runs/{run_id}/export`):** ZIP bundle (manifest format version 3, `scientific-dataset-v2`) containing requested time series, assays (with `censoring`), events, phases, sources, curations, and provenance pinned to `data_revision` and catalog fingerprint.
- **Run declarations:** runs can store workspace-scoped declarations for working volume, off-gas source, DO calibration, solutions, optical-density calibrations, and opening-zero species amounts; each change increments `runs.data_revision` and writes an audit row.

## Off-gas source

Declare the rig's composition, flow channels, and bases on the run with `PUT /api/runs/{run_id}/gas-source`. The gas-series endpoint and closures using [`from_run_declaration`](scientific-specifications.md#gas-form) read that same declaration. Correcting it increments the run's data revision and marks retained closure results from the earlier revision stale.
