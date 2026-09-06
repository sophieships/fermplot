# Concurrent ingestion and audit contention

Measured on 2026-09-05 against `e7fbadec` plus the diagnostic/benchmark tools in this change. The database was reset and migrated through `lease_token_20260904_01` before the experiment.

The global audit chain serialized these independent ingestion transactions. With four writers and 10,000 source rows each, the longest audit INSERT took 47.191 seconds, three INSERTs were simultaneously blocked, and audit INSERTs accounted for 60.0% of summed attempt time. All leases remained healthy in a separate live diagnostic sample. This is evidence of audit contention rather than an expired-lease problem.

## Environment and workload

- Client: Apple M2 Max, 12 CPU cores, 32 GiB RAM, macOS 26.6.1 arm64.
- PostgreSQL 16.14, Alpine/aarch64, in Docker with four allocated CPUs and 8,320,299,008 bytes of memory (7.75 GiB).
- A migration rehearsal and other CI work shared the host. These are loaded local-host timings, not beta forecasts or controlled comparisons of CPU/disk capacity.
- Six scenarios ran in the listed order, one batch each. Each worker ingested a separate CSV/run/source/job through the production pipeline with three value columns: Glucose (g/L), OD 600 and pH. All expected curated measurements were verified.
- Workers ran in threads with independent database sessions and normal heartbeat/progress writes. Threading, Python scheduling and local Docker differ from multiple production worker processes. Wall time includes worker claim and connection overhead; fixture creation is outside it.

## Measurements

| Source rows per writer | Writers | Curated rows | Wall seconds | Curated rows/s | Median audit INSERT ms | Max audit INSERT s | Audit share of attempt time | Blocked samples / total | Max blocked INSERTs |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1 | 3,000 | 1.640 | 1830 | 2.17 | 0.003 | 0.3% | 0 / 36 | 0 |
| 1,000 | 2 | 6,000 | 3.176 | 1889 | 2.21 | 1.583 | 33.1% | 34 / 67 | 1 |
| 1,000 | 4 | 12,000 | 6.795 | 1766 | 2.92 | 5.193 | 59.2% | 108 / 142 | 3 |
| 10,000 | 1 | 30,000 | 14.969 | 2004 | 1.39 | 0.002 | 0.0% | 0 / 280 | 0 |
| 10,000 | 2 | 60,000 | 31.081 | 1930 | 1.45 | 15.471 | 33.2% | 292 / 589 | 1 |
| 10,000 | 4 | 120,000 | 62.842 | 1910 | 6.38 | 47.191 | 60.0% | 899 / 1204 | 3 |

SQLAlchemy statement hooks timed each production `INSERT INTO audit_logs`, including trigger execution and time blocked on its locks. Each job issued two timed appends. The audit share is total audit-INSERT time divided by summed attempt durations, not by batch wall time. A read-only sampler checked waiting audit INSERTs every 25 ms plus query overhead, so the sample counts are observations rather than exact wait durations. Small sample counts do not establish a population percentile.

Throughput remained roughly flat as writer count increased, while maximum audit waits rose with concurrency. The wait observations directly establish contention; this experiment does not attribute every throughput cost to the audit lock. Median INSERT latency stays small because completion appends often reuse a head lock their transaction already owns.

## Retained footprint

The final database retained 231,000 rows in each measurement layer across 14 generated jobs. These physical sizes include table indexes; audit size sums leaf partitions. Scenarios accumulated data, so later ones ran against larger tables. WAL and temporary peak disk use were not measured.

| Relation | Before MiB | After MiB |
| --- | ---: | ---: |
| `audit_chain_head` | 0.023 | 0.023 |
| `audit_logs_partitions` | 0.312 | 0.422 |
| `measurements` | 0.125 | 211.391 |
| `measurements_normalized` | 0.055 | 95.375 |
| `measurements_raw` | 0.055 | 97.828 |
| Whole database | 10.647 | 415.624 |

## Reproduce and next decision

Use the guarded Makefile commands in [the worker runbook](../ops/ingestion-worker-liveness.md#measure-before-changing-the-audit-chain). The JSON report includes full precision timings and footprints; source data, credentials and raw SQL are excluded. Generated reports and transient logs are not checked in.

This change retains the existing chain and transaction contract. Before selecting a redesign, repeat with independent processes, representative larger sources, a known host load, and mixed API/worker writers; compare both latency and audit verification semantics. Shortening the lock lifetime or splitting chains needs its own atomicity/order/idempotency proof. The measured lock wait is a reason to investigate, not permission to weaken the audit guarantees.
