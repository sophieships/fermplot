# Measurement Storage and Infrastructure Decision

## 2026-10-14 — vanilla PostgreSQL, no plot tiers (#610, #609)

**Decision.** fermPlot keeps measurements in tuned vanilla PostgreSQL 16 with the
bounded live reads from #604 and #613. It adds no TimescaleDB hypertable, no persisted
revision-keyed plot tiers (#609), no PgBouncer, no Redis, and no retention, compression
or cold-storage change. Each option has a revisit threshold below; until one
fires, none is built.

### Evidence

All figures are measured on the same checked-in 12-run preview (fingerprint
`c4c9b432…0a3cb2`, generator `v3-corpus-2`, 74,661 rows per measurement layer) on the
host and PostgreSQL 16.14 settings recorded in
[the same-dataset baseline](same-dataset-baseline.md). The read figures are the
2026-08-29 section of [bounded-run-data.md](bounded-run-data.md), from PR #619
(merge `d25bf26d`), at the product default cap, immediate-repeat posture:

| Workload | DB phase (budget) | Total (budget) |
| --- | ---: | ---: |
| Dense run data | 226.28 ms (<= 550 ms) | 239.65 ms (<= 800 ms) |
| 12-run comparison | 1,265.89 ms (<= 3,500 ms) | 1,584.96 ms (<= 5,000 ms) |
| 12-run comparison, M=10,000 | 1,306.55 ms (<= 3,500 ms) | 1,685.05 ms (<= 5,000 ms) |

Every component of both workloads is inside its #603 provisional budget. The
comparison DB phase, which missed its budget by 129.22 ms on 2026-08-28, now has
2,234.11 ms of headroom. That miss was the only measured trigger for #609, so the
plot-tier gate does not fire.

Connections: `scripts/check-worker-compose.py` projects the production compose
ceiling at 19 connections with the export worker enabled (API 10, ingestion worker 3,
response runtime 4, export worker 2) against `max_connections = 100` and a 20-connection
operator reserve, leaving 81 connections of server headroom. The alpha owner answer on
#934 sets one concurrent user.

Storage: curated `measurements` costs 1,501.33 bytes per row including indexes
(112,091,136 bytes for 74,661 rows), and the three layers together cost about 2,316
bytes per observation. At 231,000 rows per layer, the
[audit-contention record](audit-contention.md) measured 211.4 MiB for `measurements`
and 415.6 MiB for the whole database.

### Options declined

- **TimescaleDB.** No measured storage or query bottleneck exists for it to remove.
  Converting curated `measurements` would also have to resolve nullable `ts_utc`,
  run-relative `time_hours`, UUID/workspace uniqueness, foreign-key lineage, in-place
  curation updates and the append-only migration policy. An append-only observation
  hypertable feeding the curated layer is the only shape worth benchmarking if the
  growth threshold fires.
- **Persisted plot tiers (#609).** Both read workloads meet budget on live SQL. The
  design requirements recorded on #609 (exact `data_revision` match, live fallback,
  coalesced rebuilds, separate garbage collection) apply if it is reopened.
- **PgBouncer.** The projected ceiling of 19 is a quarter of the trigger below.
- **Redis.** No shared-state requirement is measured. The API runs one uvicorn process,
  the `slowapi` limiter in `app/core/rate_limit.py` keeps its counters in that process's
  memory, and the worker queue is database-backed.
- **Retention, compression, cold storage.** Current-generation rows in all three layers
  and retained sources stay.
  Curated rows are the public read and correction surface, normalized rows carry
  quality diagnostics, and raw rows plus sources are needed to reprocess. Cross-run
  comparison of old runs is a core behaviour, so age is not a reason to move data.
  #934 records the owner answer to keep current retention. Obsolete ingestion
  generations keep their existing lifecycle from the "Stable assay generations
  amendment (2026-09-05)" of `docs/contracts/ingestion-worker.md`: a successful
  canonical replacement deletes the former generation's raw, normalized and curated
  measurement rows, assay results and import associations, and marks its job records
  superseded without deleting them.

The ingestion-storage benchmark protocol added to #610 on 2026-09-18 (per-layer, index,
evidence-JSONB and WAL cost under durable settings, #833) was not run. It becomes the
first step when the growth threshold below fires.

### Revisit thresholds

Reopen this decision when any of these is measured or deployed:

1. **Read budget miss.** Any component of the dense run-data or 12-run comparison
   workload misses its #603 provisional budget (table above, full table in
   [same-dataset-baseline.md](same-dataset-baseline.md#provisional-regression-budgets))
   on the pinned corpus or on a production-shaped corpus. Reopen #609 first.
2. **Connections.** The projected ceiling printed by `scripts/check-worker-compose.py`
   exceeds 75 of 100 server connections, or `pg_stat_activity` on a deployed database
   shows more than 75 connections in use for longer than five minutes. Evaluate
   PgBouncer.
3. **Measurement growth.** `pg_total_relation_size('measurements')` on a deployed
   database exceeds 4 GiB, the memory of the alpha host (t4g.medium). At the measured
   1,501 bytes per row that is about 2.86 million curated rows. Past that size the
   warm-cache timings above no longer describe production reads; rerun the #603
   baseline and the #833 storage protocol on a corpus of that size, then reconsider
   TimescaleDB and retention.
4. **API replicas.** More than one API process or replica is deployed. The in-memory
   rate-limit counters then stop being shared, which is the first measured
   shared-state requirement; evaluate Redis or a database-backed limiter.
