# Bounded Run-Data Query Evidence

This record closes the measurement work for issue #604. It appends to, and does
not rewrite, the historical [same-dataset baseline](same-dataset-baseline.md) from
issue #603. The purpose is to measure the shared retained-measurement SQL seam at
the application and PostgreSQL boundaries, including the cases where the requested
cap does not reduce a series.

## Dataset and environment

Measurements were captured on 2026-08-28 from a freshly migrated, guarded
`fermplot_test` database on port 5532. The database contained deterministic
development identities, the global metric catalog, and exactly the same checked-in
12-run Fictional Company History preview as the #603 baseline:

- corpus fingerprint
  `c4c9b4324123bde496813a43abb4676f3d46d2dbeb6cb628aa304893c10a3cb2`;
- generator revision `v3-corpus-2`;
- 12 runs and 74,661 curated measurements; and
- zero load failures.

The host was an Apple M2 Max with 32 GiB RAM on macOS 26.6.1 and Python
3.13.7. PostgreSQL was 16.14 with 128 MB `shared_buffers`, 4 MB `work_mem`,
4 GB `effective_cache_size`, and 100 maximum connections. The API process and
plan sessions set `random_page_cost=1.1`, matching the production Compose
posture. `pg_stat_database.stats_reset` was null and `pg_stat_statements` was
not installed. No statistics reset, index change, schema change, or database
outside the guarded test target was used.

## Application-boundary timing

One uvicorn process used the opt-in performance middleware. `curl` ran on the
same host over loopback. “First” is the first request of that shape in this
application process; “repeat” immediately repeats it. The database had already
been populated and scanned, so neither posture is a cold PostgreSQL cache test.
Response bytes are ASGI body bytes and client time includes loopback receipt.

The compatibility shapes exactly match #603: run detail uses
`max_points=10000`, and comparison uses `alignment=relative` with
`max_points_per_series=10000`. Every individual series is below 10,000, so the
new selector correctly retains all 14,135 dense-run points and all 74,661
comparison points. Those shapes demonstrate compatibility overhead; they do
not demonstrate bounded-row reduction.

| Workload | Posture | DB fetch | Python transform | Validation | Residual | Hydrated / output points | Bytes | ASGI send | Total ASGI / client |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense run, M=10,000 | first | 590.03 ms | 25.56 ms | 1.11 ms | 111.00 ms | 14,135 / 14,135 | 217,236 | 0.38 ms | 734.89 / 733.39 ms |
| Dense run, M=10,000 | repeat | 519.17 ms | 26.90 ms | 1.10 ms | 32.79 ms | 14,135 / 14,135 | 217,236 | 0.36 ms | 582.92 / 581.48 ms |
| 12-run comparison, M=10,000 | first | 3,559.27 ms | 289.64 ms | 2.81 ms | 198.67 ms | 74,661 / 74,661 | 7,050,263 | 0.47 ms | 4,076.61 / 4,068.99 ms |
| 12-run comparison, M=10,000 | repeat | 4,279.22 ms | 289.55 ms | 2.72 ms | 220.53 ms | 74,661 / 74,661 | 7,050,263 | 0.42 ms | 4,819.42 / 4,807.49 ms |

The actual product defaults are M=1,000 for both endpoints. Ten of the dense
run's 23 series and 20 of the comparison's 246 run/metric series exceed that
cap. Every other sparse series is returned whole, as required by the run-data
contract. The retained total may be below `series_count * M` because under-cap
series are not padded and extrema ties can emit one point.

| Workload | Posture | DB fetch | Python transform | Validation | Residual | Hydrated / output points | Bytes | ASGI send | Total ASGI / client |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense run, default M=1,000 | first | 516.87 ms | 19.98 ms | 0.88 ms | 35.28 ms | 10,398 / 10,398 | 163,336 | 0.34 ms | 576.15 / 574.32 ms |
| Dense run, default M=1,000 | repeat | 427.45 ms | 21.64 ms | 0.88 ms | 25.97 ms | 10,398 / 10,398 | 163,336 | 0.41 ms | 478.48 / 477.10 ms |
| 12-run comparison, default M=1,000 | first | 3,641.07 ms | 265.67 ms | 2.36 ms | 177.76 ms | 68,121 / 68,121 | 6,444,942 | 0.43 ms | 4,109.06 / 4,100.82 ms |
| 12-run comparison, default M=1,000 | repeat | 3,629.22 ms | 258.48 ms | 2.35 ms | 178.39 ms | 68,121 / 68,121 | 6,444,942 | 0.40 ms | 4,089.58 / 4,080.62 ms |

The `db_fetch` phase includes parent-run authorization reads, the bounded
metadata query, retained-row SQL, driver transfer, and SQLAlchemy hydration. It
is not PostgreSQL execution time alone. `python_transform` starts after
hydration and covers response grouping and point construction. The residual
includes dependency resolution, uninstrumented endpoint work, FastAPI's second
response-model pass, and JSON encoding; it is not pure encoding time.
`asgi_body_send_ms` measures time awaiting uvicorn, not proxy, browser, or real
network transfer.

## Matched pre-change application baseline

The pre-change application was rerun from exact commit `d5dee32` in a fresh
detached worktree and process. It used the same restored deterministic corpus,
dense run, ordered set of 12 runs, workspace, loopback client, timing middleware,
response-byte boundary, and `random_page_cost=1.1` posture as the after-state
process. This removes the request-cap and planner-posture mismatch in the
historical #603 observations.

| Workload | Posture | DB fetch | Python transform | Validation | Residual | Hydrated / output points | Bytes | ASGI send | Total ASGI / client |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense run, M=10,000 | first | 454.71 ms | 97.51 ms | 1.11 ms | 102.93 ms | 14,135 / 14,135 | 217,236 | 0.45 ms | 660.52 / 663.79 ms |
| Dense run, M=10,000 | repeat | 424.15 ms | 96.34 ms | 1.10 ms | 29.62 ms | 14,135 / 14,135 | 217,236 | 0.31 ms | 553.60 / 552.88 ms |
| Dense run, default M=1,000 | first | 458.28 ms | 102.65 ms | 0.90 ms | 29.13 ms | 14,135 / 10,398 | 163,336 | 0.38 ms | 594.03 / 592.61 ms |
| Dense run, default M=1,000 | repeat | 463.91 ms | 100.53 ms | 0.87 ms | 30.71 ms | 14,135 / 10,398 | 163,336 | 0.33 ms | 598.22 / 597.53 ms |
| 12-run comparison, M=10,000 | first | 2,949.58 ms | 1,264.96 ms | 2.67 ms | 231.45 ms | 74,661 / 74,661 | 7,050,263 | 1.47 ms | 4,466.80 / 4,463.55 ms |
| 12-run comparison, M=10,000 | repeat | 3,070.76 ms | 1,241.85 ms | 2.56 ms | 231.54 ms | 74,661 / 74,661 | 7,050,263 | 0.61 ms | 4,561.59 / 4,560.03 ms |
| 12-run comparison, default M=1,000 | first | 2,814.84 ms | 1,223.30 ms | 2.39 ms | 215.40 ms | 74,661 / 68,121 | 6,444,942 | 0.36 ms | 4,272.11 / 4,269.28 ms |
| 12-run comparison, default M=1,000 | repeat | 3,177.84 ms | 1,226.28 ms | 2.38 ms | 196.28 ms | 74,661 / 68,121 | 6,444,942 | 0.45 ms | 4,614.43 / 4,616.11 ms |

The old implementation hydrated the full matching measurement set at both cap
values. The M=1,000 shape reduced points only after ORM hydration, proving that
its smaller payload than M=10,000 was caused by the request cap rather than by
the new SQL boundary.

## Matched before/after comparison

Structural changes compare identical request shapes. Output points and bytes are
unchanged within every matched row, so they demonstrate scientific and wire
compatibility. Hydration is unchanged for M=10,000 because every series is under
that cap. At M=1,000, the new SQL seam moves the existing reduction before ORM
construction: dense-run hydration falls 14,135 to 10,398 (26.4%), and comparison
hydration falls 74,661 to 68,121 (8.8%). These are implementation deltas; the
24.8% and 8.6% payload differences between M=10,000 and M=1,000 remain
request-shape effects, not before/after improvements.

| Matched shape | Before hydrated / output / bytes | After hydrated / output / bytes | Interpretation |
| --- | ---: | ---: | --- |
| Dense, M=10,000 | 14,135 / 14,135 / 217,236 | 14,135 / 14,135 / 217,236 | All series under cap; no row reduction expected. |
| Dense, M=1,000 | 14,135 / 10,398 / 163,336 | 10,398 / 10,398 / 163,336 | 3,737 discarded points no longer cross the ORM boundary. |
| Comparison, M=10,000 | 74,661 / 74,661 / 7,050,263 | 74,661 / 74,661 / 7,050,263 | All series under cap; no row reduction expected. |
| Comparison, M=1,000 | 74,661 / 68,121 / 6,444,942 | 68,121 / 68,121 / 6,444,942 | 6,540 discarded points no longer cross the ORM boundary. |

Timing cells below are `before -> after (after - before)`. They are matched
single-process observations, not controlled latency estimates. In particular,
DB movement varies across first and repeat comparison requests, while Python
transformation consistently drops because full-set grouping and reduction left
Python. No unconditional total-latency improvement is inferred.

| Shape / posture | DB fetch | Python transform | Validation | Residual | ASGI send | Total ASGI | Client |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense M=10,000 first | 454.71 -> 590.03 (+135.32) | 97.51 -> 25.56 (-71.95) | 1.11 -> 1.11 (+0.00) | 102.93 -> 111.00 (+8.07) | 0.45 -> 0.38 (-0.07) | 660.52 -> 734.89 (+74.37) | 663.79 -> 733.39 (+69.60) |
| Dense M=10,000 repeat | 424.15 -> 519.17 (+95.02) | 96.34 -> 26.90 (-69.44) | 1.10 -> 1.10 (+0.00) | 29.62 -> 32.79 (+3.17) | 0.31 -> 0.36 (+0.05) | 553.60 -> 582.92 (+29.32) | 552.88 -> 581.48 (+28.60) |
| Dense M=1,000 first | 458.28 -> 516.87 (+58.59) | 102.65 -> 19.98 (-82.67) | 0.90 -> 0.88 (-0.02) | 29.13 -> 35.28 (+6.15) | 0.38 -> 0.34 (-0.04) | 594.03 -> 576.15 (-17.88) | 592.61 -> 574.32 (-18.29) |
| Dense M=1,000 repeat | 463.91 -> 427.45 (-36.46) | 100.53 -> 21.64 (-78.89) | 0.87 -> 0.88 (+0.01) | 30.71 -> 25.97 (-4.74) | 0.33 -> 0.41 (+0.08) | 598.22 -> 478.48 (-119.74) | 597.53 -> 477.10 (-120.43) |
| Comparison M=10,000 first | 2,949.58 -> 3,559.27 (+609.69) | 1,264.96 -> 289.64 (-975.32) | 2.67 -> 2.81 (+0.14) | 231.45 -> 198.67 (-32.78) | 1.47 -> 0.47 (-1.00) | 4,466.80 -> 4,076.61 (-390.19) | 4,463.55 -> 4,068.99 (-394.56) |
| Comparison M=10,000 repeat | 3,070.76 -> 4,279.22 (+1,208.46) | 1,241.85 -> 289.55 (-952.30) | 2.56 -> 2.72 (+0.16) | 231.54 -> 220.53 (-11.01) | 0.61 -> 0.42 (-0.19) | 4,561.59 -> 4,819.42 (+257.83) | 4,560.03 -> 4,807.49 (+247.46) |
| Comparison M=1,000 first | 2,814.84 -> 3,641.07 (+826.23) | 1,223.30 -> 265.67 (-957.63) | 2.39 -> 2.36 (-0.03) | 215.40 -> 177.76 (-37.64) | 0.36 -> 0.43 (+0.07) | 4,272.11 -> 4,109.06 (-163.05) | 4,269.28 -> 4,100.82 (-168.46) |
| Comparison M=1,000 repeat | 3,177.84 -> 3,629.22 (+451.38) | 1,226.28 -> 258.48 (-967.80) | 2.38 -> 2.35 (-0.03) | 196.28 -> 178.39 (-17.89) | 0.45 -> 0.40 (-0.05) | 4,614.43 -> 4,089.58 (-524.85) | 4,616.11 -> 4,080.62 (-535.49) |

The #603 figures remain historical context rather than implementation deltas:
they used M=10,000 and the then-default `random_page_cost=4`. Its repeat dense
observation was 473.11 ms DB, 103.56 ms Python, and 619.95 ms total ASGI; its
repeat comparison was 3,124.36 ms DB, 1,304.20 ms Python, and 4,667.00 ms total
ASGI. The matched tables above, not those historical values, support attribution
to this branch.

## PostgreSQL plans

Each production statement was compiled from the shared selector with the same
workspace/run/filter domain as the API request. Plans used
`EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON)` and ran twice in one
session after `SET LOCAL random_page_cost=1.1`. `actual rows` is the root
statement output before driver/ORM work. Repeat buffers are shared hit/read and,
when present, temp read/write blocks. Both metadata statements return bounded
run/metric aggregates; retained statements return only IDs selected by the
floor-bucket algorithm joined to their ORM columns.

| Query shape | Actual rows | First / repeat planning | First / repeat execution | Repeat buffers | Nodes and indexes |
| --- | ---: | ---: | ---: | ---: | --- |
| Dense metadata | 23 | 1.140 / 0.138 ms | 20.62 / 15.88 ms | 14,332 / 0 | aggregate, hash join, sort; `idx_measurements_run_time` |
| Dense retained, M=1,000 | 10,398 | 0.723 / 0.484 ms | 200.37 / 195.40 ms | 42,267 / 0; temp 698 / 699 | window aggregate, incremental sort, append, nested loop; `idx_measurements_run_quality`, `measurements_pkey` |
| Comparison metadata | 246 | 0.206 / 0.168 ms | 106.52 / 98.47 ms | 75,645 / 0 | aggregate, gather merge, incremental sort, memoized nested loop; `idx_measurements_run_time`, `measurement_types_pkey` |
| Comparison retained, M=1,000 | 68,121 | 0.479 / 0.419 ms | 1,045.57 / 1,039.19 ms | 79,616 / 0; temp 8,122 / 7,333 | window aggregate, merge/hash joins, append, sort; `measurements_pkey` plus measurement and metric scans |
| Dense retained, M=10,000 | 14,135 | 1.271 / 0.489 ms | 92.61 / 87.67 ms | 57,215 / 0; temp 951 / 953 | under-cap append, window aggregate, nested loop; `idx_measurements_run_quality`, `measurements_pkey` |
| Comparison retained, M=10,000 | 74,661 | 0.520 / 0.455 ms | 1,094.37 / 1,067.98 ms | 79,616 / 0; temp 8,682 / 7,894 | under-cap append, window aggregate, merge/hash joins, sort; `measurements_pkey` plus measurement and metric scans |

The M=1,000 comparison plan reports PostgreSQL 8 KiB temp blocks: 8,122 read
blocks are 63.45 MiB, 7,333 written blocks are 57.29 MiB, and their aggregate
block traffic is 120.74 MiB. This is evidence about the current live-query cost,
not authorization for a setting or index change. The server repeats its
1.04-second retained selection while the repeat application DB phase is
3.63 seconds; the difference includes the aggregate statement, other endpoint
reads, PostgreSQL-to-driver transfer, row conversion, and ORM construction.

PostgreSQL 16 has no `EXPLAIN ... SERIALIZE`. As a rough output-conversion and
server/client-boundary approximation, the exact statement outputs were streamed
with text `COPY (...) TO STDOUT` through psycopg and discarded immediately. This
is not HTTP JSON encoding, ORM hydration, proxy transfer, or browser receipt.

| Query shape | Rows / text bytes | First / repeat discarded-COPY time |
| --- | ---: | ---: |
| Dense metadata | 23 / 1,709 | 18.71 / 13.82 ms |
| Dense retained, M=1,000 | 10,398 / 7,628,581 | 240.70 / 242.07 ms |
| Comparison metadata | 246 / 17,714 | 88.47 / 85.69 ms |
| Comparison retained, M=1,000 | 68,121 / 50,111,569 | 1,587.59 / 1,594.97 ms |

The COPY retained-row payload includes full persisted ORM columns and repeated
metadata, so its bytes must not be compared directly with the smaller public
HTTP response fields.

## Budget and plot-tier decision

Against the provisional immediate-repeat budgets in the #603 record, dense run
detail meets every component at the product default. Default comparison meets
the Python, validation, residual, response-byte, ASGI-send, and 5.0-second total
budgets. Its 3,629.22 ms DB phase exceeds the 3.5-second component budget by
129.22 ms (3.7%). The compatibility comparison is not bounded on this corpus
and also exceeds that DB component budget on its recorded repeat.

That is a literal live-query budget miss, so issue #609 should not be closed as
“not needed.” It is enough to keep the plot-tier gate open for investigation,
but not enough by itself to justify tier schema work: the total request remains
within budget, only 20 of 246 series are reducible at the product default, and
the plan exposes a live-query temp-spill/transfer boundary that should be
re-profiled under representative concurrency first. No tier, index, cache,
revision, or server-setting change is made here.

## Reproduction and limitations

The repository retains no private identifiers, raw curl output, raw timing logs,
literal compiled SQL, or full JSON plans. Reset, migration, seeds, and corpus load
were all run through `app.db.test_database` against explicit identical test DSNs.
The instrumented app used that same guard and the development persona. An explicit logger handler made the
sanitized performance records visible without changing product logging:

```bash
cd backend
TEST_DATABASE_URL='<guarded disposable URL>' \
TEST_MIGRATION_DATABASE_URL='<same guarded disposable URL>' \
ENV=development AUTH_MODE=disabled \
PERFORMANCE_TIMING_ENABLED=true RATE_LIMIT_DATA='100/minute' \
PGOPTIONS='-c random_page_cost=1.1' UV_NO_SYNC=1 \
uv run python -m app.db.test_database run -- \
  uv run python -c "import logging,sys,uvicorn; \
logger=logging.getLogger('app.core.performance'); \
logger.handlers=[logging.StreamHandler(sys.stdout)]; \
logger.setLevel(logging.INFO); logger.propagate=False; \
uvicorn.run('app.main:app',host='127.0.0.1',port=8123,log_level='info')"
```

Use the interactive identifier handling and sanitized curl shapes in the #603
baseline's reproduction appendix. Its `read -r -p` prompt form is Bash-only;
for a portable Bash/zsh prompt use `printf 'Prompt: ' >&2; IFS= read -r NAME`.
Add the default shapes by omitting
`max_points` from run detail and `max_points_per_series` from comparison. Compile
the metadata and retained statements from
`app.services.retained_measurements`, set `random_page_cost` locally, and run
each JSON plan twice without saving its literal binds.

The observations do not measure a production proxy, real network, browser parse
or chart rendering, concurrent users, cold PostgreSQL cache, or production
hardware. They do not establish CPU or memory improvements because process RSS
was not isolated from the interpreter and corpus load. The 12-run preview is
deliberately reproducible but has mostly under-cap series; a denser production-
shaped corpus remains necessary before choosing persisted plot tiers.

## 2026-08-29 — projected columns and a single filtered-set scan (#613)

This section appends to, and does not rewrite, the 2026-08-28 record above. It
measures the follow-up #604 deferred: the retained *row count* was
bounded, but every retained row still crossed the driver boundary as a full
`Measurement` plus `MeasurementType` entity, and the per-series aggregate ran as
a second full scan of the same filtered set.

The change is two structural edits to the shared seam:

1. the retained statement projects only the columns both endpoints publish —
   measurement id, run id, variable name, display name, unit, `time_hours`,
   `ts_utc`, `value_numeric`, `quality`, and the pre-reduction point count — so
   no entity, and no JSONB `measurement_metadata`, is transferred or constructed;
   and
2. the per-series aggregates and the retained-row windows read one
   `filtered_measurements` CTE inside one statement, so the filtered set is
   scanned and metric-joined once per request instead of once per statement.

### Dataset and environment

Same checked-in 12-run Fictional Company History preview as the sections above:
corpus fingerprint
`c4c9b4324123bde496813a43abb4676f3d46d2dbeb6cb628aa304893c10a3cb2`, generator
revision `v3-corpus-2`, 12 runs, 74,661 curated measurements, zero load
failures. It was reloaded through `app.db.load_demo_corpus` into a freshly
reset, migrated and seeded guarded test database on port 5532, followed by one
`ANALYZE` so both processes planned against identical statistics. Host, runtime
and server are unchanged: Apple M2 Max with 32 GiB RAM on macOS 26.6.1, Python
3.13.7, PostgreSQL 16.14 with 128 MB `shared_buffers`, 4 MB `work_mem`, 4 GB
`effective_cache_size`, 100 maximum connections. The API processes and the plan
session used `random_page_cost=1.1`. No statistics reset, index change, schema
change, server setting, or database outside the guarded test target was used.

"Before" is exact commit `ec6b180` (the merge of #612) in a separate detached
worktree and process on its own port; "after" is this branch. Both used the same
restored corpus, the same dense run, the same ordered set of 12 runs, the same
workspace and persona, the same loopback client, the same timing middleware, and
the same response-byte boundary.

### Response compatibility

The four matched request shapes were captured from both processes and compared
byte for byte. **Every body is byte-identical**, and both processes reported the
same response sizes as the 2026-08-28 record: 217,236 and 163,336 bytes for the
dense run at M=10,000 and the M=1,000 default, and 7,050,263 and 6,444,942 bytes
for the 12-run comparison. Hydrated and output row counts are unchanged in every
matched row, so this is a transfer-shape change only.

### Matched application-boundary timing

Cells are `before -> after (after - before)` in milliseconds. They are matched
single-process observations, not controlled latency estimates.

| Shape / posture | DB fetch | Python transform | Validation | Residual | ASGI send | Total ASGI | Client |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense M=10,000 first | 569.99 -> 242.25 (-327.74) | 26.12 -> 3.17 (-22.95) | 1.12 -> 1.09 (-0.03) | 111.60 -> 83.81 (-27.79) | 0.25 -> 0.22 (-0.03) | 715.45 -> 332.61 (-382.84) | 724.16 -> 347.32 (-376.84) |
| Dense M=10,000 repeat | 526.38 -> 293.60 (-232.78) | 26.21 -> 3.01 (-23.20) | 1.09 -> 1.08 (-0.01) | 48.13 -> 9.03 (-39.10) | 0.23 -> 0.21 (-0.02) | 606.23 -> 310.83 (-295.40) | 603.30 -> 307.92 (-295.38) |
| Dense M=1,000 first | 571.62 -> 218.23 (-353.39) | 19.97 -> 2.43 (-17.54) | 0.91 -> 0.85 (-0.06) | 25.04 -> 9.88 (-15.16) | 0.21 -> 0.21 (+0.00) | 620.41 -> 233.73 (-386.68) | 618.71 -> 232.57 (-386.14) |
| Dense M=1,000 repeat | 467.99 -> 226.28 (-241.71) | 18.72 -> 2.41 (-16.31) | 0.86 -> 0.86 (+0.00) | 21.50 -> 7.66 (-13.84) | 0.20 -> 0.19 (-0.01) | 511.51 -> 239.65 (-271.86) | 510.21 -> 238.33 (-271.88) |
| Comparison M=10,000 first | 3,819.53 -> 1,235.85 (-2,583.68) | 288.75 -> 178.21 (-110.54) | 2.63 -> 2.60 (-0.03) | 198.11 -> 85.93 (-112.18) | 0.35 -> 0.40 (+0.05) | 4,335.37 -> 1,521.18 (-2,814.19) | 4,325.03 -> 1,514.14 (-2,810.89) |
| Comparison M=10,000 repeat | 3,884.82 -> 1,306.55 (-2,578.27) | 296.73 -> 261.09 (-35.64) | 2.52 -> 3.56 (+1.04) | 205.97 -> 94.28 (-111.69) | 0.32 -> 0.34 (+0.02) | 4,412.02 -> 1,685.05 (-2,726.97) | 4,406.00 -> 1,676.99 (-2,729.01) |
| Comparison M=1,000 first | 3,485.28 -> 1,264.76 (-2,220.52) | 259.04 -> 80.13 (-178.91) | 2.39 -> 2.31 (-0.08) | 178.94 -> 74.09 (-104.85) | 0.23 -> 0.26 (+0.03) | 3,948.29 -> 1,440.66 (-2,507.63) | 3,939.82 -> 1,432.95 (-2,506.87) |
| Comparison M=1,000 repeat | 3,780.76 -> 1,265.89 (-2,514.87) | 268.10 -> 218.53 (-49.57) | 2.49 -> 3.20 (+0.71) | 188.61 -> 77.30 (-111.31) | 0.25 -> 0.25 (+0.00) | 4,257.27 -> 1,584.96 (-2,672.31) | 4,254.47 -> 1,577.48 (-2,676.99) |

Hydrated and output points are identical within every matched row: 14,135 /
14,135 for the dense run at M=10,000, 10,398 / 10,398 at the M=1,000 default,
74,661 / 74,661 for the comparison at M=10,000, and 68,121 / 68,121 at its
M=1,000 default.

Two cautions on reading the table. First, `python_transform` varies between
otherwise identical after-state repeats (80.13 ms and 218.53 ms for the same
comparison shape) because interpreter memory behaviour, not request work,
dominates it at this size; the DB column is the stable one. Second, the
validation column is not a clean attribution: the before commit still built its
responses through `model_validate`, and #618 replaced that with direct model
construction on `main` after `ec6b180`, so part of that sub-millisecond column
belongs to #618 rather than to this branch.

### PostgreSQL plans

Each production statement was compiled from the shared selector with the same
workspace, run, and filter domain as the API request, then run twice in one
session under `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` after setting
`random_page_cost=1.1`. `actual rows` is the root statement output before
driver work. The after state has **one** statement per request where the before
state had two, and its retained-row output carries one extra row: the bounded
aggregate payload travels back as a single JSON row rather than a second query.

| Query shape | Actual rows | First / repeat planning | First / repeat execution | Repeat shared hit / read | Repeat temp read / written |
| --- | ---: | ---: | ---: | ---: | ---: |
| Before, dense metadata | 23 | 0.245 / 0.168 ms | 19.23 / 17.48 ms | 879 / 0 | 0 / 0 |
| Before, dense retained M=1,000 | 10,398 | 2.194 / 0.476 ms | 192.66 / 193.24 ms | 42,267 / 0 | 698 / 699 |
| Before, dense retained M=10,000 | 14,135 | 0.436 / 0.468 ms | 88.29 / 85.75 ms | 57,215 / 0 | 951 / 953 |
| Before, comparison metadata | 246 | 0.259 / 0.215 ms | 98.37 / 93.67 ms | 75,505 / 0 | 0 / 0 |
| Before, comparison retained M=1,000 | 68,121 | 0.474 / 0.525 ms | 1,064.16 / 1,044.81 ms | 79,560 / 0 | 8,123 / 7,334 |
| Before, comparison retained M=10,000 | 74,661 | 0.449 / 0.486 ms | 1,070.32 / 1,076.08 ms | 79,560 / 0 | 8,683 / 7,895 |
| After, dense run data M=1,000 | 10,399 | 2.063 / 0.856 ms | 142.76 / 138.90 ms | 42,359 / 0 | 0 / 0 |
| After, dense run data M=10,000 | 14,136 | 0.687 / 0.593 ms | 93.51 / 92.97 ms | 57,307 / 0 | 0 / 0 |
| After, comparison run data M=1,000 | 68,122 | 0.661 / 0.600 ms | 565.20 / 559.13 ms | 79,560 / 0 | 5,902 / 5,107 |
| After, comparison run data M=10,000 | 74,662 | 0.547 / 0.581 ms | 510.88 / 522.98 ms | 79,560 / 0 | 6,124 / 5,330 |

At the product default the comparison request's server-side work falls from
1,044.81 + 93.67 ms across two statements to 559.13 ms in one, and its second
full scan — the 75,505 buffers the metadata aggregate used to touch — is gone
because both halves read the same materialized CTE.

### Sort spill

The M=1,000 comparison still spills, but less: 8,123 read and 7,334 written
8 KiB blocks (63.46 and 57.30 MiB, 120.76 MiB of aggregate block traffic) become
5,902 read and 5,107 written (46.11 and 39.90 MiB, 86.01 MiB aggregate), a 28.8%
reduction. The dense run stops spilling entirely at both caps: 698 / 699 and
951 / 953 blocks become 0 / 0, because the narrow shared CTE keeps its window
input inside `work_mem`.

The three-sort pipeline is unchanged, and #613's proposal to collapse it was
evaluated and rejected on correctness rather than cost. A single `row_number()`
over `(value_numeric, source_rank)` plus a count cannot reproduce both tie rules
the run-data contract fixes: equal minima and equal maxima must both select the
*earliest* row in source order, which needs `source_rank` ascending under an
ascending value order and ascending under a descending value order. No single
sort key serves both, so collapsing the pipeline would change selected
measurement IDs rather than refactor them, and the contract's fixture oracle
pins those IDs. The remaining spill is evidence for #610's `work_mem` question,
not authorization to change a server setting here.

### Server-to-client transfer

PostgreSQL 16 has no `EXPLAIN ... SERIALIZE`, so the exact statement outputs
were again streamed with text `COPY (...) TO STDOUT` through psycopg and
discarded immediately. This is not HTTP JSON encoding, ORM hydration, proxy
transfer, or browser receipt.

| Query shape | Rows / text bytes | First / repeat discarded-COPY time |
| --- | ---: | ---: |
| Before, dense metadata | 23 / 1,709 | 15.64 / 14.32 ms |
| Before, dense retained M=1,000 | 10,398 / 7,628,581 | 277.77 / 242.94 ms |
| Before, comparison metadata | 246 / 17,714 | 72.57 / 73.49 ms |
| Before, comparison retained M=1,000 | 68,121 / 50,111,569 | 1,386.41 / 1,622.91 ms |
| After, dense run data M=1,000 | 10,399 / 1,685,393 | 136.66 / 134.81 ms |
| After, comparison run data M=1,000 | 68,122 / 11,057,002 | 562.64 / 570.75 ms |

At the product default the comparison request moves 11,057,002 bytes where it
moved 50,129,283 across its two statements, a 77.9% reduction, and per retained
row 735.9 bytes becomes 162.3. The dense run falls from 7,630,290 to 1,685,393
bytes, a 77.9% reduction as well. The response those bytes produce is unchanged
at 6,444,942 and 163,336 bytes, so the ratio of transferred bytes to published
bytes falls from 7.78 to 1.72 for the comparison and from 46.71 to 10.32 for the
dense run.

### Budget and gate re-evaluation

Against the provisional immediate-repeat budgets in the #603 record, both
workloads now meet every component at the product default:

| Workload (repeat, M default) | DB | Python | Validation / residual | Bytes / ASGI send | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense run data — budget | <= 550 ms | <= 150 ms | <= 10 / 100 ms | <= 250 KiB / 5 ms | <= 800 ms |
| Dense run data — measured | 226.28 ms | 2.41 ms | 0.86 / 7.66 ms | 159.5 KiB / 0.19 ms | 239.65 ms |
| 12-run comparison — budget | <= 3.5 s | <= 1.5 s | <= 25 / 300 ms | <= 7.5 MiB / 10 ms | <= 5.0 s |
| 12-run comparison — measured | 1,265.89 ms | 218.53 ms | 3.20 / 77.30 ms | 6.15 MiB / 0.25 ms | 1,584.96 ms |

The 129.22 ms DB-component miss recorded on 2026-08-28 is closed: the comparison
DB phase is 1,265.89 ms against a 3,500 ms budget, 2,234.11 ms of headroom. The
compatibility M=10,000 comparison, which was also over that component budget,
now repeats at 1,306.55 ms.

That removes the live-query budget miss that kept #609's persisted plot-tier
gate open on this corpus. It is not by itself a decision to close #609: the
12-run preview remains mostly under-cap, the M=1,000 comparison still spills
temp blocks, and none of this was re-profiled under representative concurrency
or on production hardware. No tier, index, cache, revision, or server-setting
change is made here.

### Reproduction and limitations

The reproduction recipe is unchanged from the appendix above, with two
additions: seed the metric catalog and the deterministic development identities
before loading the corpus, and send the seeded company-history persona header
alongside `X-Workspace-ID` so the request resolves inside the corpus workspace.
Compile the single run-data statement from `app.services.retained_measurements`
for the plan and COPY rows; the before-state worktree still exposes the separate
retained and metadata statements.

The limitations recorded on 2026-08-28 all still apply: no production proxy,
real network, browser parse or chart rendering, concurrent users, cold
PostgreSQL cache, or production hardware; no CPU or memory claim, because
process RSS was not isolated; and a denser production-shaped corpus remains
necessary before choosing persisted plot tiers.

## 2026-12-07: readers on channel rows (#66)

### Dataset and environment

The loader created all 12 runs of the checked-in Fictional Company History
preview with zero failures. The manifest lists 94,497 source points. The
database holds 93,361 points in 204 channel rows. Entry 3 is the densest run
with 20,224 points. The corpus fingerprint is
`f023cb353ef9048309919250caf2ed9eec53bf500869971371128f40e25d410e` and the
generator revision is `v4-mechanistic-12`. The preview differs from 2026-08-29,
so the timing and payload comparisons are not like for like.

The host was an Apple M2 Max with 32 GiB RAM on macOS 27.0.1 and Python 3.13.11.
PostgreSQL 16.16 ran in the Compose container on port 5532 with 128 MB
`shared_buffers`, 4 MB `work_mem`, 4 GB `effective_cache_size`, and 100 maximum
connections. The API and plan sessions used `random_page_cost=1.1`.
`pg_stat_database.stats_reset` was null and `pg_stat_statements` was absent.
The guarded test database was reset, migrated, and seeded with development
identities and the metric catalog. The three
[canonical-unit plans](../ops/empty-database-bootstrap.md#5-settings) supplied
units before loading. One `ANALYZE` followed the load.

### Application-boundary timing

One uvicorn process used timing middleware and loopback `curl` at default
M=1,000. Medians use five calls after first and repeat. Loads are pre-request
one-minute `uptime` averages. Times are in milliseconds.

| Workload | Posture | Load | DB fetch | Python transform | Validation | Residual | Hydrated / output points | Bytes | ASGI send | Total ASGI / client |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense run | first | 3.97 | 254.19 | 14.07 | 113.68 | 182.44 | 18,879 / 10,181 | 1,978,351 | 0.11 | 565.62 / 569.31 |
| Dense run | repeat | 3.97 | 59.62 | 13.11 | 62.59 | 36.43 | 18,879 / 10,181 | 1,978,351 | 0.09 | 172.60 / 173.46 |
| Dense run | median of five | 3.89 × 5 | 48.71 | 12.88 | 57.51 | 32.21 | 18,879 / 10,181 | 1,978,351 | 0.09 | 153.70 / 154.68 |
| 12-run comparison | first | 3.97 | 387.66 | 0.30 | 216.29 | 112.00 | 86,334 / 70,130 | 13,479,813 | 0.16 | 721.70 / 721.01 |
| 12-run comparison | repeat | 3.89 | 450.25 | 0.21 | 262.63 | 107.18 | 86,334 / 70,130 | 13,479,813 | 0.11 | 824.41 / 827.34 |
| 12-run comparison | median of five | 3.89 × 5 | 307.30 | 0.20 | 226.02 | 105.37 | 86,334 / 70,130 | 13,479,813 | 0.10 | 641.45 / 645.90 |

Hydrated points count the filtered series input. The DB phase includes
decoding and decimation. Validation includes response-construction reads.
ASGI body bytes matched the client count.

Both repeats exceed the #603 validation budgets (10 / 25 ms for dense run /
comparison) and payload budgets (250 KiB / 7.5 MiB). They meet the other
component and total budgets.

### PostgreSQL plan

| Posture | Rows | Planning (ms) | Execution (ms) | Shared hit / read | Temp read / written |
| --- | ---: | ---: | ---: | ---: | ---: |
| First | 204 | 2.646 | 12.837 | 1,205 / 0 | 0 / 0 |
| Repeat | 204 | 0.542 | 12.671 | 1,205 / 0 | 0 / 0 |

Both plans used `idx_measurement_channels_workspace_run` and
`uq_runs_id_workspace`, hash joins, a memoized nested loop, `WindowAgg`, and
in-memory sorts. Each result row is a channel chunk. Buffers are 8 KiB blocks.

### Reproduction and limitations

Use the guarded setup and the [baseline curl shapes](same-dataset-baseline.md#reproducibility-appendix).
Omit both caps and set `series_representation` to `acquisition-v1` in the
run-data query and comparison body. Use `alignment=relative` and manifest run
order. Compile `app.services.channel_fetch.stored_channel_statement` for the
same workspace and runs with bound parameters. Run `EXPLAIN (ANALYZE, BUFFERS)`
twice in one session at `random_page_cost=1.1`.

Single-client loopback excludes cold cache, production concurrency, and
browser rendering. The response shape and runtime also changed since August.
