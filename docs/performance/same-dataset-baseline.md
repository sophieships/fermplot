# Same-Dataset Performance Baseline

This record closes issue #603 with one bounded, reproducible corpus. It does not
combine the beta row-count comment with a separately generated storage estimate and
does not extrapolate these local observations to beta or production.

## Dataset and environment

Measurements were captured on 2026-08-28 from a freshly migrated disposable
`fermplot_test` database containing only deterministic development identities, the
global metric catalog, and the checked-in 12-run Fictional Company History preview.
The corpus fingerprint was
`c4c9b4324123bde496813a43abb4676f3d46d2dbeb6cb628aa304893c10a3cb2`, generator
revision `v3-corpus-2`, with 12 runs, 12 sources/uploads, and 74,661 rows in each
measurement layer. The load reported zero failures.

The host was an Apple M2 Max with 32 GiB RAM on macOS 26.6.1, Python 3.13.7. The
database was PostgreSQL 16.14 in the existing Alpine Docker container, with 128 MB
`shared_buffers`, 4 MB `work_mem`, 4 GB `effective_cache_size`, and server maximum
100 connections. The local container retained its default `random_page_cost=4`; the
production-shaped Compose configuration uses 1.1, so planner choices must be checked
again there.

The exact-count report was captured with:

```bash
DATABASE_URL='<guarded disposable URL>' make db-performance-baseline \
  BASELINE_ARGS='--exact-measurement-counts --statement-limit 20 --statement-timeout-ms 30000 --api-processes 1 --worker-processes 1 --pool-size 10 --pool-max-overflow 20'
```

## Storage attribution

The database occupied 185,334,807 bytes. Retained CSV sources occupied 762,232 bytes,
or 63,519.33 bytes per run/source. Measurement allocation was 172,924,928 bytes,
14,410,410.67 bytes per run on average.

| Layer | Rows | Heap bytes | Index bytes | TOAST bytes | Total bytes | Bytes/row |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Raw | 74,661 | 11,870,208 | 19,259,392 | 8,192 | 31,170,560 | 417.49 |
| Normalized | 74,661 | 18,579,456 | 11,042,816 | 8,192 | 29,663,232 | 397.31 |
| Curated | 74,661 | 33,726,464 | 78,315,520 | 8,192 | 112,091,136 | 1,501.33 |

Curated indexes were the dominant single allocation: 78.3 MB, 69.9% of curated
storage and 45.3% of all three measurement layers. That observation is attribution,
not a recommendation to remove an index; the JSON command report carries each index's
size and observed scan counters for workload-specific review.

## API timing

One uvicorn process used the opt-in timing middleware. Requests came from `curl` on
the same host, so client totals include loopback transfer but no production proxy or
real network. Response bytes are ASGI body bytes. The selected dense run had 14,135
points across 23 series; the comparison returned all 74,661 points across 246 series.
The run list returned all 12 run summaries.

| Workload | Posture | DB fetch | Python transform | Model validation | Residual | Bytes | ASGI send | Total ASGI / client |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense run data | first request in process | 512.01 ms | 108.03 ms | 1.18 ms | 131.75 ms | 217,236 | 0.27 ms | 757.95 / 758.56 ms |
| Dense run data | immediate repeat | 473.11 ms | 103.56 ms | 1.14 ms | 36.35 ms | 217,236 | 0.24 ms | 619.95 / 616.48 ms |
| 12-run comparison | first request | 3,130.75 ms | 1,307.74 ms | 2.67 ms | 232.85 ms | 7,050,263 | 0.65 ms | 4,688.82 / 4,693.03 ms |
| 12-run comparison | immediate repeat | 3,124.36 ms | 1,304.20 ms | 2.67 ms | 221.61 ms | 7,050,263 | 0.46 ms | 4,667.00 / 4,670.20 ms |
| 12-run list | first profiled call | 12.23 ms | 0.18 ms | 0.01 ms | 6.35 ms | 8,016 | 0.19 ms | 19.71 / 19.84 ms |
| 12-run list | immediate repeat | 4.69 ms | 0.17 ms | 0.01 ms | 5.15 ms | 8,016 | 0.16 ms | 10.77 / 11.41 ms |

The database had already been populated and scanned before the app process started.
Therefore “first” means the first request in that application process, not a cold
PostgreSQL page cache. The residual includes dependencies, uninstrumented endpoint
work, FastAPI's response pass, and JSON encoding; it is not pure encoding time. ASGI
send time measures the application/server boundary, not client transfer.

PostgreSQL 16 `COPY (SELECT ...) TO STDOUT` with a discarded local client sink took
0.13 s for the dense selection and 0.42 s for the 12-run selection. These are rough
server/output-boundary checks, not HTTP JSON or network measurements.

## Representative plans

No statistics reset was requested. `pg_stat_database.stats_reset` was null on the
fresh database and `pg_stat_statements` was unavailable. Every plan used
`EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON)` and was immediately repeated.
The first plan execution still followed corpus load and exact-count scans, so it is not
claimed as cold-cache evidence.

| Query shape | First / repeat execution | Repeat root buffers | Plan evidence |
| --- | ---: | ---: | --- |
| Dense run data, 14,135 rows | 71.21 / 37.55 ms | 4,590 hit, 293 read | bitmap scan via `idx_measurements_run_time`, hash join, sort |
| 12-run comparison, 74,661 rows | 360.96 / 355.33 ms | 46,666 hit, 2,748 read | run index-only scan, measurement scan/hash join, incremental sort |
| 12-run list, 12 rows | 0.04 / 0.03 ms | 4 hit, 0 read | `idx_runs_workspace_created_id` index scan |
| Latest-job raw read, 8,935 rows | 3.61 / 1.75 ms | 197 hit, 0 read | bitmap scan via `idx_raw_job_id` |

The application DB phase is much longer than the corresponding server execution plan
because it also includes driver transfer and SQLAlchemy ORM hydration. The comparison
then spends another 1.30 s grouping and constructing 74,661 Python point objects. This
is evidence for bounded/revisioned reads, not evidence for an unmeasured new index.

## Isolated ingestion

The first 11 preview runs were loaded, then the guarded database-delta harness wrapped
the resumable load of the twelfth run. That run retained a 90,798-byte source and wrote
8,935 raw, normalized, and curated rows.

| Phase | Rows | Elapsed | Process RSS high-water |
| --- | ---: | ---: | ---: |
| Parse | 8,935 | 0.9750 s | 166.95 MiB |
| Normalize | 8,935 | 2.8561 s | 192.91 MiB |
| Validate | 8,935 | 0.2387 s | 192.91 MiB |
| Curate | 8,935 | 2.3734 s | 271.62 MiB |

Measured pipeline phases totalled 6.4432 s (1,386 rows/s); the resumable loader took
about 9 s end to end (about 993 rows/s). macOS reports `ru_maxrss` in bytes; the stored
step records identify that convention. Linux records current RSS from
`/proc/self/statm` and converts `getrusage` KiB high-water to bytes.

The isolated workload generated 45,748,752 WAL bytes and grew the database by
15,228,928 bytes. Changed allocations were 7,905,280 curated, 3,686,400 raw,
3,571,712 normalized, 40,960 assay results, and 8,192 bytes each for ingestion jobs,
samples, and uploads. These are allocation deltas for one run, not logical payload
sizes and not a production write-rate forecast.

## Reproducibility appendix

The repository retains no historical shell transcript, literal COPY/EXPLAIN SQL, raw
`curl` output, timing logs, or JSON reports. Thus exact commands and raw values cannot
be independently verified; these sanitized shapes are a repeat procedure.

From `backend/`, start one process with `PERFORMANCE_TIMING_ENABLED=true uv run uvicorn
app.main:app --port 8000` and its guarded database environment. Supply the non-secret
origin and private workspace/run identifiers interactively; never save the identifiers.

```bash
PERF_API_ORIGIN='http://127.0.0.1:8000'
PERF_DEV_PERSONA='company-scientist'
read -r -p 'Workspace UUID: ' PERF_WORKSPACE_ID
read -r -p 'Dense run UUID: ' PERF_DENSE_RUN_ID
read -r -p 'JSON array of 12 run UUIDs: ' PERF_RUN_IDS_JSON

for posture in first repeat; do
  curl -sS -o /dev/null -w "$posture %{time_total}\n" \
    -H "X-Dev-Persona: $PERF_DEV_PERSONA" -H "X-Workspace-ID: $PERF_WORKSPACE_ID" "$PERF_API_ORIGIN/api/runs/$PERF_DENSE_RUN_ID/data?max_points=10000"
done
for posture in first repeat; do
  printf '{"run_ids":%s,"alignment":"relative","max_points_per_series":10000}\n' \
    "$PERF_RUN_IDS_JSON" | curl -sS -o /dev/null -w "$posture %{time_total}\n" \
    -H 'Content-Type: application/json' -H "X-Dev-Persona: $PERF_DEV_PERSONA" -H "X-Workspace-ID: $PERF_WORKSPACE_ID" \
    --data-binary @- "$PERF_API_ORIGIN/api/runs/compare"
done
for posture in first repeat; do
  curl -sS -o /dev/null -w "$posture %{time_total}\n" \
    -H "X-Dev-Persona: $PERF_DEV_PERSONA" -H "X-Workspace-ID: $PERF_WORKSPACE_ID" "$PERF_API_ORIGIN/api/runs?limit=50&offset=0"
done
```

Run COPY through the `fermplot_perf` libpq service from `database-baseline.md`:

```bash
time PGSERVICE=fermplot_perf psql -X -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
COPY (SELECT ... FROM ... WHERE ...) TO STDOUT;
SQL
```

Run each of the four endpoint-equivalent SELECT shapes twice in the same session:

```bash
PGSERVICE=fermplot_perf psql -X -v ON_ERROR_STOP=1 <<'SQL'
EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON) SELECT ...;
EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON) SELECT ...; -- same SELECT
SQL
```

The unavailable SELECT text is a retained limitation; do not invent it. For isolated
ingestion, load entries 1–11, then let the resumable loader select entry 12 under the
delta harness. Supply guarded test DSNs plus `PERF_WORKSPACE` and `PERF_ACTOR`:

```bash
cd backend
read -r -p 'Workspace selector: ' PERF_WORKSPACE
read -r -p 'Operator label: ' PERF_ACTOR
TEST_DATABASE_URL='<guarded disposable test URL>' \
TEST_MIGRATION_DATABASE_URL='<same guarded disposable test URL>' \
uv run python -m app.db.test_database run -- uv run python -m app.db.load_demo_corpus \
  --manifest sample-data/v3/company_history_preview/manifest.jsonl --workspace "$PERF_WORKSPACE" \
  --actor "$PERF_ACTOR" --limit 11 --progress-every 0
TEST_DATABASE_URL='<guarded disposable test URL>' \
TEST_MIGRATION_DATABASE_URL='<same guarded disposable test URL>' \
uv run python -m scripts.performance.database_delta -- \
  uv run python -m app.db.load_demo_corpus --manifest sample-data/v3/company_history_preview/manifest.jsonl \
  --workspace "$PERF_WORKSPACE" --actor "$PERF_ACTOR" --limit 12 --progress-every 0
```

Table provenance is field-level: storage uses `database.size_bytes` and each matching
`relations[]` object's `row_count`, `heap_bytes`, `index_bytes`, `toast_bytes`, and
`total_bytes`; bytes/row is `total_bytes / row_count`. API columns use
`endpoint_phases.<phase>.duration_ms`, `framework_encoding_residual_ms`,
`response_bytes`, `asgi_body_send_ms`, `total_asgi_ms`, and `curl` `time_total` × 1000,
matched by route and request order. COPY uses external `time` elapsed output. Plan rows
use JSON `Execution Time`, root-plan shared hit/read blocks, actual rows, and node
types/relation/index names. Ingestion rows use `rows_parsed`, `rows_normalized`,
`rows_validated`, or `rows_curated` plus `elapsed_seconds` and
`process_rss_high_water_bytes` under `step_details.<phase>`; the delta paragraph
uses `wal_bytes`, `database_growth_bytes`, and `relation_growth_bytes`. The budget
table is a declared threshold table, not another measurement output.

## Provisional regression budgets

The API budgets govern immediate-repeat requests in the already-populated, previously
scanned local posture described above. They do not govern the first request in a new
application process, cold PostgreSQL cache, proxy/network behavior, beta, or production,
and they are not product SLOs. Thus the dense-run residual budget applies to the
36.35 ms repeat observation, not the recorded 131.75 ms first-process observation.

| Workload | DB | Python | Validation / residual | Bytes / ASGI send | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense run data | <= 550 ms | <= 150 ms | <= 10 / 100 ms | <= 250 KiB / 5 ms | <= 800 ms |
| 12-run comparison | <= 3.5 s | <= 1.5 s | <= 25 / 300 ms | <= 7.5 MiB / 10 ms | <= 5.0 s |
| 12-run list | <= 15 ms | <= 2 ms | <= 2 / 10 ms | <= 10 KiB / 5 ms | <= 25 ms |

For one preview ingestion of at least 8,000 rows per layer: measured phase total must
stay at or below 7 s, end-to-end time at or below 10 s, throughput at or above 900
rows/s, process RSS high-water at or below 320 MiB, database growth at or below 17
MiB/run, and WAL at or below 50 MiB/run. Retained source bytes are budgeted separately
at 128 KiB/run for this preview family.

## Connections and decision triggers

With the profiling app running, the report observed two connections: one active
baseline connection and one idle application connection. The current one-process API
configuration has a theoretical SQLAlchemy ceiling of 30 connections (`pool_size=10`,
`max_overflow=20`). Adding one worker process with the same defaults raises the planned
ceiling to 60, leaving 40 of the server's 100 connections. Preserve at least 25
connections for PostgreSQL/system/operator reserve.

- Evaluate PgBouncer when the projected app ceiling exceeds 75, or sustained observed
  use breaches that reserve. Do not infer the need from process count alone.
- Evaluate TimescaleDB only after the bounded, representative read/write benchmark
  still identifies a time-series storage/query bottleneck that PostgreSQL cannot meet.
- Evaluate Redis only for a measured need not solved by database aggregates or
  revision-keyed immutable HTTP payloads.

## Constraints carried into follow-on work

- Key and rebuild chart tiers by `data_revision`; coalesce rebuilds.
- Bump a run revision once per bulk job, not per measurement row. A comparison revision
  composes the revisions of every included run.
- Prefer immutable `?rev=...` payload URLs after revisioning exists.
- Define deterministic downsampling ties (earliest timestamp), NULL behavior, and NaN
  behavior in the contract.
- A database worker queue needs leases, crash recovery, retry limits, dead-lettering,
  and optional `LISTEN/NOTIFY` wakeups.
- Replay idempotency needs job-tagged writes plus delete-by-job-ID, or an equivalent
  upsert mechanism.
- A future `202` upload response requires polling/SSE and a frontend contract migration.

This issue intentionally does not add queues, revisioning, downsampling, Redis,
TimescaleDB, or PgBouncer. It measures the boundaries those decisions must satisfy.

## 2026-08-29 amendment: the validation column is response construction (#614)

This section amends, and does not rewrite, everything above. No historical value in
this file changed; no budget threshold changed.

### What the phase now means

Issue #603's instrumentation (PR #611) exposed a `response_model_validation` phase by
rewriting the run-list, comparison, and run-data endpoints from direct model
construction to `Model.model_validate({...})`. Issue #614 restored direct construction
in all three. The phase keeps its name, and from this date it is to be read as
**response construction**: it times the endpoint building its response model, and
Pydantic validating that model as it is constructed.

FastAPI's own `response_model` pass runs after the endpoint returns, so it has never
been inside this column. It sits in `framework_encoding_residual_ms` together with
dependency resolution, uninstrumented endpoint work, and JSON encoding — the same
placement `bounded-run-data.md` records as "FastAPI's second response-model pass".

Therefore, in the "API timing" table above, read "Model validation" as response
construction; in the "Provisional regression budgets" table, read the
"Validation / residual" column as "response construction / residual". The thresholds
themselves are unchanged and still govern immediate-repeat requests in the local
posture described above.

### Matched re-measurement

Captured 2026-08-29 on the same host family as the #604 record (Apple M2 Max, 32 GiB,
macOS 26.6.1, Python 3.13.7, PostgreSQL 16.14 in the Compose container on port 5532),
against a freshly migrated, guarded, disposable test database seeded with the
deterministic development identities, the global metric catalog, and the same
checked-in 12-run Fictional Company History preview — corpus fingerprint
`c4c9b4324123bde496813a43abb4676f3d46d2dbeb6cb628aa304893c10a3cb2`, generator
revision `v3-corpus-2`, 12 runs, 74,661 curated measurements, zero load failures.

Both states used the `bounded-run-data.md` reproduction posture: one uvicorn process
per state, `PERFORMANCE_TIMING_ENABLED=true`, `PGOPTIONS='-c random_page_cost=1.1'`,
loopback `curl`, and the **product default** caps (no `max_points`, no
`max_points_per_series`). The pre-change state was run from `origin/main` at the merge
of #612 in a separate detached worktree and process. Identifiers were supplied from
the local database and are not recorded here. Each process answered one unmatched
readiness probe before the measured requests, so "first" is the first request of that
shape, not the process's very first byte.

| State | Workload | Posture | DB fetch | Python transform | Response construction | Residual | Bytes | ASGI send | Total ASGI / client |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | Dense run, default M | first | 595.58 ms | 19.28 ms | 0.88 ms | 118.62 ms | 163,336 | 0.21 ms | 739.74 / 735.87 ms |
| Before | Dense run, default M | repeat | 514.52 ms | 19.11 ms | 0.87 ms | 25.41 ms | 163,336 | 0.21 ms | 564.47 / 561.17 ms |
| Before | 12-run comparison, default M | first | 3,635.26 ms | 269.88 ms | 2.51 ms | 188.29 ms | 6,444,942 | 0.78 ms | 4,116.27 / 4,111.14 ms |
| Before | 12-run comparison, default M | repeat | 3,301.92 ms | 264.08 ms | 2.41 ms | 182.34 ms | 6,444,942 | 0.32 ms | 3,774.62 / 3,766.39 ms |
| Before | 12-run list | first | 12.05 ms | 0.17 ms | 0.01 ms | 4.93 ms | 8,016 | 0.17 ms | 17.96 / 17.89 ms |
| Before | 12-run list | repeat | 3.94 ms | 0.16 ms | 0.01 ms | 4.86 ms | 8,016 | 0.14 ms | 10.16 / 9.72 ms |
| After | Dense run, default M | first | 568.88 ms | 20.14 ms | 0.89 ms | 136.01 ms | 163,336 | 0.28 ms | 728.73 / 727.40 ms |
| After | Dense run, default M | repeat | 582.76 ms | 19.25 ms | 0.92 ms | 25.46 ms | 163,336 | 0.26 ms | 630.95 / 629.61 ms |
| After | 12-run comparison, default M | first | 4,012.66 ms | 269.93 ms | 2.44 ms | 190.84 ms | 6,444,942 | 0.57 ms | 4,502.78 / 4,491.74 ms |
| After | 12-run comparison, default M | repeat | 4,207.65 ms | 267.77 ms | 2.40 ms | 182.57 ms | 6,444,942 | 0.59 ms | 4,678.45 / 4,675.29 ms |
| After | 12-run list | first | 11.92 ms | 0.18 ms | 0.01 ms | 6.19 ms | 8,016 | 0.19 ms | 19.16 / 19.09 ms |
| After | 12-run list | repeat | 3.87 ms | 0.16 ms | 0.01 ms | 4.91 ms | 8,016 | 0.13 ms | 9.69 / 9.67 ms |

Output points and response bytes are identical in every matched row, so the change is
wire-compatible. Cells below are `before -> after (after - before)`.

| Shape / posture | Response construction | Residual | Total ASGI |
| --- | ---: | ---: | ---: |
| Dense, default M, first | 0.88 -> 0.89 (+0.01) | 118.62 -> 136.01 (+17.40) | 739.74 -> 728.73 (-11.02) |
| Dense, default M, repeat | 0.87 -> 0.92 (+0.05) | 25.41 -> 25.46 (+0.05) | 564.47 -> 630.95 (+66.48) |
| Comparison, default M, first | 2.51 -> 2.44 (-0.07) | 188.29 -> 190.84 (+2.54) | 4,116.27 -> 4,502.78 (+386.51) |
| Comparison, default M, repeat | 2.41 -> 2.40 (-0.01) | 182.34 -> 182.57 (+0.23) | 3,774.62 -> 4,678.45 (+903.83) |
| 12-run list, first | 0.01 -> 0.01 (-0.00) | 4.93 -> 6.19 (+1.25) | 17.96 -> 19.16 (+1.20) |
| 12-run list, repeat | 0.01 -> 0.01 (-0.00) | 4.86 -> 4.91 (+0.05) | 10.16 -> 9.69 (-0.47) |

### Interpretation

The construction phase and the residual are unchanged within this harness's noise, at
most 0.05 ms on the phase and 2.6 ms on the residual for the two shapes whose repeat
posture is comparable. `Model(**fields)` and `Model.model_validate(mapping)` each run
one Pydantic validation, and FastAPI's `response_model` pass runs either way, so the
#614 premise that #611 introduced a second product-visible validation is not supported
by this measurement. The change is structural: the endpoints again build their
responses the way they did before instrumentation, and the phase name now describes
what is actually timed.

The total-ASGI movement in these rows is DB-phase variance on a single-sample harness
(the comparison DB phase moved 3.30–4.21 s across four observations of an unchanged
query), not an effect of this change. No latency conclusion is drawn from it, and the
`bounded-run-data.md` finding that the default comparison exceeds the 3.5-second DB
component budget still stands, unchanged, as issue #609's evidence.

## 2026-08-29 amendment: the plan statements now compile from the code (#615)

This section appends to, and does not rewrite, everything above. No historical value in
this file changed; no budget threshold changed; nothing was re-measured for it.

### The helper

`make db-compile-statements`, which runs
`backend/scripts/performance/compile_statements.py`, prints the representative read
statements this record plans. Each is compiled from the same code the request path
builds it with, against the PostgreSQL dialect with `literal_binds=False`, so every
bound value stays a placeholder. It opens no connection and needs no `DATABASE_URL`,
and its listing carries no workspace identifier, no run identifier, and no bound
number — the redaction posture this record already requires.

| Shape | Request | Built by |
| --- | --- | --- |
| `dense-run` | `GET /api/runs/{run_id}/data` | `_domain_filters` and `_run_data_statement`, `backend/app/services/retained_measurements.py` |
| `comparison` | `POST /api/runs/compare` | the same two, at the request's run-id arity |
| `run-list` | `GET /api/runs` | `_run_summary_columns`, `_apply_run_discovery_filters` and `_run_sort_criteria`, `backend/app/api/endpoints/runs.py` |
| `raw-job-read` | the ingestion normalize step | `job_raw_measurements_query`, `backend/app/services/ingestion_pipeline.py` |

`--script explain` and `--script copy` emit the runnable psql form of one shape, which
prompts for the private identifiers and never writes them anywhere. The commands are in
`database-baseline.md`; for the shapes below they replace the two `SELECT ...` blocks in
the reproducibility appendix above.

### Which of the four plan rows this makes reproducible

| Plan row above | Shape | Status |
| --- | --- | --- |
| 12-run list, 12 rows | `run-list` | Reproducible. The statement is the one this record planned. |
| Latest-job raw read, 8,935 rows | `raw-job-read` | Reproducible. The statement is the one this record planned. |
| Dense run data, 14,135 rows | `dense-run` | Historical only. |
| 12-run comparison, 74,661 rows | `comparison` | Historical only. |

These measurements were captured from #611, before #612 and #613 replaced the run-data
read. The shape those two rows planned — one unbounded selection of every filtered
`measurements`/`measurement_types` row, ordered by run, metric code and `time_hours`,
hydrated in full — **no longer exists anywhere in the repository**. It is not
reconstructed here, and the appendix's instruction not to invent it still stands. The
two rows remain historical context; the plans for the statement that replaced it are
recorded in `bounded-run-data.md` for #612 and again for #613.

The same holds for the two `COPY (SELECT ...) TO STDOUT` timings, 0.13 s and 0.42 s:
they streamed that same unbounded selection. `--script copy` re-runs the boundary check
against today's bounded selection, so the procedure is reproducible even though those
two numbers are not a comparison baseline.

Nothing else in this record depends on the removed shape. The storage attribution, the
`--exact-measurement-counts` report, the API timing procedure, the isolated ingestion
harness, the connection observations, and every budget threshold are unchanged.

### Exercised

On 2026-08-29 the full recipe was run end to end against a freshly migrated, guarded,
disposable test database on port 5532 holding only the deterministic development
identities, the global metric catalog, and the same checked-in 12-run Fictional Company
History preview (fingerprint
`c4c9b4324123bde496813a43abb4676f3d46d2dbeb6cb628aa304893c10a3cb2`, generator revision
`v3-corpus-2`), after one `ANALYZE`. All four `--script explain` scripts and the
`dense-run --script copy` script ran to completion with the identifiers supplied only at
the prompt. No timings are recorded from that exercise: this amendment changes what can
be re-run, not what was measured.
