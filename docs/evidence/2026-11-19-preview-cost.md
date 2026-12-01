# Response preview cost by input size, 2026-11-19

Wall time and memory of one unsaved response preview (`prepare_scalar_preview`,
`services/retained_execution.py`) by the number of points it reads. #1993 asked whether
previews could run inline in the API process. The cutoff Sophie accepted was p95 ≤ 1 s and
peak ≤ 100 MB on the largest input the preview allows (`PREVIEW_ROW_LIMIT`, 1,000,000 rows).

Measured at `9b7e84078` (main at `6e43dafb5` plus the instrument) on Sophie's laptop (macOS,
12 cores, Python 3.13.11, PostgreSQL 16.16 in the compose test server), between 08:33 and
08:40 UTC. Other sessions were running at the same time, and the load average was 72 to 222,
so the times are high and vary a lot. Memory does not depend on load.

## Method

From the repository root, with the compose `db` service up. One process per size, so the
RSS high-water figure for each size is a clean reading:

    make preview-cost-benchmark PREVIEW_COST_ARGS='--points 20000'
    make preview-cost-benchmark PREVIEW_COST_ARGS='--points 200000 --calls 5 --warmups 1 --traced-calls 1'

Each run resets the checkout's guarded test database. It seeds one run with N points of one
metric, one per second, in curated rows and production channel rows: 2% bad, 4% suspect,
1% NaN. It also writes a source file of N rows. Each method then gets the warm-up calls, the
timed calls, and the `tracemalloc` calls after them. The deadline is 600 s, not production's
10 s, so the whole cost shows. `PREVIEW_STATEMENT_MS` (5,000) still applies. The methods
are `sample_mean:v1` and `rate:v1` with `fit: log_linear`, the costliest registered method
(an exact `Fraction` least-squares fit and a second pass for residual autocorrelation).

## Result

| Points | Method | Timed calls | p50 s | p95 s | max s | Python peak MiB | RSS delta MiB |
|---:|---|---:|---:|---:|---:|---:|---:|
| 20,000 | `sample_mean:v1` | 20 | 0.67 | 0.81 | 0.88 | 2.9 | 13.1 |
| 20,000 | `rate:v1` | 20 | 0.97 | 1.26 | 1.38 | 3.2 | 0.0 |
| 200,000 | `sample_mean:v1` | 5 | 10.48 | 18.22 | 18.22 | 18.2 | 55.1 |
| 200,000 | `rate:v1` | 5 | 8.28 | 9.08 | 9.08 | 21.0 | 5.8 |

The RSS delta is the process high-water growth over the import baseline (128–131 MiB). The
second method at a size shows only the growth beyond the first.

1,000,000 points was not run. Time and memory both grow about linearly with N, which gives
roughly 40–50 s and 100 MiB of Python allocations for one preview at that size.

## Reading

At 20,000 points the costliest method already exceeds 1 s at p95, and at 200,000 points
every preview takes several seconds and tens of megabytes. The cutoff fails, so previews stay
in the worker as a job kind with a null receipt instead of running inline in the API.

At 200,000 points the preview is close to its 10 s wall deadline. Under production's
deadline, a preview of a few hundred thousand points up to the row bound refuses with
`preview_deadline_exceeded`. Above the bound, the count made before extraction refuses it
first with `preview_input_limit`.
