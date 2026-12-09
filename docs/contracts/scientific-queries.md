# Typed scientific queries

Locked decisions for `POST /api/scientific-queries` and
`POST /api/scientific-queries/estimate`. Related contracts: [run comparison](run-comparison.md),
[run data](run-data.md), [scientific response jobs](scientific-response-jobs.md).

## Shared preparation service (2026-09-06)

One detached preparation service, `app/services/series_queries.py`, owns the assembly
that `POST /api/runs/compare` and `GET /api/runs/{run_id}/data` previously carried
inside their handlers. It takes the caller's read-only scientific session and returns a
closed result that survives the transaction: the ordered consumed run revisions, the
comparison catalog pin, the epoch, per-series descriptors (acquisition, run, source kind,
native origin, metric identity and version, unit identity and symbol, method, basis, run
origin, selected anchor and coordinate frame), sparse equal-length times, timestamps,
values, qualities and gap markers, per-series original, retained and excluded counts, the
missing-series reasons, the structured selection diagnostics, the quality and eligibility
exclusions, the number of discovered native series and the actual point budget with its
reduction algorithm and version. Descriptors carry the catalogue row fingerprint.

Both legacy routes are adapters over that service. Their wire shapes, cache protocol,
`comparison_revision_mismatch` and `run_data_revision_mismatch` semantics, warning sets
and ordering are unchanged. The legacy pre-enforcement comparison error body stays
attached to `POST /api/runs/compare` alone; every other caller of the shared run resolver
returns a generic 404 in both modes.

Discovery counting is a separate seam, `count_discovered_series`. It counts on channel
rows the native series and plottable points the channel reader gives the same selection
with every quality kept. A channel row that the hour window, the phase, a point's unit
review or an applied value override does not divide is counted in SQL from its
constants and the missing elements of its value array. Only the other rows are fetched
with their points, and none are once both counts are past their ceilings. Each count
stops one past its ceiling. A curated row with no channel form is not counted. A quality
filter never reduces the discovered-series count: a series the caller filtered out
still occupies the selection's budget.

## Query kinds and selection (2026-09-06)

`kind` discriminates the request and the result. Every route is viewer-scoped,
private/no-store, and reads one bounded scientific snapshot.

Every list selector also carries an outer schema bound — 512 run and acquisition IDs,
64 metric and response IDs — so an unbounded list never reaches an `IN` query. Those
bounds sit far above the budget ceilings below, which is where a realistic oversized
selection is refused with the limit, the requested amount and the allowance.

- `series` takes explicit ordered run IDs, optional ordered metric UUIDs, optional
  acquisition bindings, relative or absolute alignment, an optional event anchor and
  phase filter, an optional inclusive interval, an optional quality list, a point budget
  and optional event and phase overlays read from the same snapshot. Metric UUIDs bind to
  their exact catalogue codes; an unknown UUID refuses the whole set with
  `404 metric_not_found`.
- `responses` takes an experiment, an optional explicit response selection and an
  optional ordered run subset, and returns retained scalar cells with independent
  freshness and job state. It carries no planned design context.
- `table` takes the same selection plus value sorting and returns the approved matrix
  page with its planned units, conditions and complete cohort totals.

`responses` and `table` read prepared results through `read_study_matrix` only. They
never evaluate a method, never scan observations and never enqueue work. A
cell that is `uncomputed`, `stale` or `unavailable` is reported as such, and the result
carries one `recompute` command naming the existing scientist operation, its path, the
exact runs and the exact active spec versions that would refresh it.

## Budgets and whole-operation refusal (2026-09-06)

| Limit | Value |
| --- | --- |
| Interactive request body | 64 KiB |
| Serialized payload | 5 MiB |
| Series runs / metrics / discovered series | 12 / 8 / 48 |
| Series points per series | 4–2,000, default 1,000 |
| Series retained points | 48,000 |
| Capped eligible observations | 1,000,000 |
| Prepared home runs / explicit references / responses | 500 / 12 / 12 |
| Prepared page | default 50, maximum 200 |
| Statement / transaction / lock timeout | 5 s / 10 s / 250 ms |

Run and experiment visibility is resolved before any count, hint or metric binding, so a
hidden or mixed-workspace run, experiment or response is a generic
`404 {"code": "not_found"}` whatever else the request asks for, and a caller who can see
none of the requested runs learns nothing about whether a metric UUID exists.

Exceeding a ceiling refuses the whole operation: `422` (or `413` for the byte
ceilings) with `{"code": "scientific_query_refused", "refusals": [...]}`, where each
refusal names the limit, the requested amount and the allowance. Nothing is silently
truncated and no work is queued in place of a refusal. Snapshot budget exhaustion remains
`503 scientific_read_unavailable`.

`/estimate` resolves the same visibility, then reports the effective limits, the bounded
counts and every refusal the query would raise, without extracting a single observation.
When the request shape alone is inadmissible it skips discovery entirely. Its
`projected_retained_points` sums each discovered series' own eligible count capped at the
point budget, which is the exact ceiling extraction can reach, and is null once the
series ceiling is itself exceeded. The retained-point ceiling is applied to that bound
before extraction and to the actual retained count afterwards. Both discovery counts stop
one step past their ceiling, so refusing an oversized selection never costs as much as
serving it.

Every route that opens a scientific snapshot releases it when its handler returns, not
when the response has been transmitted, so a slow reader cannot exhaust the transaction
budget after a successful body has already gone out. A query result is serialized once,
against its own byte ceiling, and those exact bytes are the response body.

## Shared interactive preparation admission (2026-09-06)

`POST /api/scientific-queries` holds one slot from the shared database-backed counters in
`app/services/scientific_admission.py`: 60 admissions per principal per minute, 300 per
workspace per minute, at most 2 concurrent per principal and 8 per workspace. The same
`scientific_preparation_admissions` rows count every interactive preparation, so a query,
a held response preview and a template aggregate preparation compete for one allowance.
Exhausting a limit is `429` carrying the admission's own structured detail
(`preparation_rate_exceeded` or `preparation_concurrency_exceeded`, with `scope` and
`limit`).

The slot is taken in a short writable control transaction that commits before the
scientific snapshot opens, so no admission or workspace control lock is held while the
query reads, and a refused admission never opens a snapshot at all. The slot is released
in a second short transaction whether the query succeeded, refused or raised. Its
30-second expiry — the 10 s transaction budget plus serialization headroom — bounds a slot
whose request died before release. An admission row is ephemeral control state: this path
writes no domain row, receipt or audit entry, and the operation stays classified as a
workspace read.

`POST /api/scientific-queries/estimate` takes no slot. It runs bounded discovery counts
and never extracts, so admitting it would spend the caller's concurrency allowance on the
call whose purpose is to avoid spending it. Both routes carry the shared `RATE_LIMIT_DATA`
limiter.

The 64 KiB request ceiling reads the declared `Content-Length`; a request that declares no
length is bounded by the server's own body limits instead.

## Amendment — 2026-09-20: a series response follows the requested metric order

A `series` query that names `metric_ids` returns its series grouped by run in the order those
metric UUIDs were requested, not in alphabetical order of the stored metric codes. Metrics the
request did not name — it named none, or a run carries a series outside the named set — keep the
existing code order behind the named ones. The saved evidence of a comparison is therefore drawn
in the order the reader chose, and an artifact's charts appear in the order its title names them.

This governs `POST /api/scientific-queries` and the artifact preparation built on it. It does not
reach `GET /api/runs/{run_id}/data`, whose `metrics` selector remains a filter that does not
reorder `variables` (`docs/contracts/run-data.md`).

The order is a presentation order. It reaches an artifact's `payload_hash`, which is the digest of
the rendered evidence, and no other hash: `input_vector_hash`, `presentation_hash`,
`definition_hash` and therefore `dedup_key` are all computed from order-independent inputs, so
evidence prepared before this amendment keeps its stored payload, its digest and its freshness.

## Amendment — 2026-10-11: the demo account's heavy reads share the preparation allowance

Every demo visitor signs in as the one demo account, so the per-principal allowance above is
one ceiling across all of them on every route that takes a slot. `POST /api/runs/compare`,
`GET /api/runs/{run_id}/export` and `GET /api/experiments/{experiment_id}/export` also take
a slot (`demo_preparation` in `app/api/admission.py`) when the caller is the demo account,
on top of each visitor's per-address `RATE_LIMIT_DATA` budget. They take no slot for any
other caller.

## Amendment — 2026-10-12: one run-resolver refusal

Workspace enforcement is no longer a deployment setting, so the pre-enforcement comparison
error body is gone: `POST /api/runs/compare` refuses a missing or hidden run with
`404 comparison_runs_not_found` and no run ids, like every other caller of the shared run
resolver.
