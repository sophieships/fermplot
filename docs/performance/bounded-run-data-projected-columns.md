# Bounded Run-Data Query Evidence, Projected Columns

## 2026-08-29 — projected columns and a single filtered-set scan (#613)

The [2026-08-28 record](bounded-run-data.md) measured a bound on the retained
row count. Each retained row still crossed the driver boundary as a full
`Measurement` plus `MeasurementType` entity, and the per-series aggregate made
a second full scan of the filtered set. This measurement covers both changes.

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

The database held the same checked-in 12-run Fictional Company History preview:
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

Follow the [2026-08-28 recipe](bounded-run-data.md#reproduction-and-limitations),
with two additions. Seed the metric catalog and the deterministic development identities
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
