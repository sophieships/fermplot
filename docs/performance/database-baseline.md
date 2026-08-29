# Database Performance Baseline

Use the operator baseline to collect storage, row-count, index-use, query-ID, and
connection evidence from one PostgreSQL database without exposing its identity:

```bash
DATABASE_URL='<operator PostgreSQL URL>' \
  make db-performance-baseline \
  BASELINE_ARGS='--exact-measurement-counts --statement-limit 20 --statement-timeout-ms 30000 --api-processes 1 --worker-processes 0 --pool-size 10 --pool-max-overflow 20'
```

The JSON report is read-only and transaction-scoped to the requested statement
timeout. It omits the connection target, credentials, database and role identity,
statement text, bound values, and object IDs. It includes normalized query IDs only
when `pg_stat_statements` is available. Treat the report itself as operational data:
row counts, relation names, sizes, activity, and timing can still reveal deployment
characteristics.

PostgreSQL statistics provide estimated row counts by default. The
`--exact-measurement-counts` option executes `count(*)` against raw, normalized, and
curated measurement tables. Those scans can be expensive on a large database; use a
realistic timeout and run them during an appropriate operating window. A timeout
stops the report rather than returning a mixture of snapshots.

## Optional PostgreSQL 16 query profiling

`pg_stat_statements` is an operator-controlled diagnostic, not an application
migration. Do not enable it by default. On PostgreSQL 16, an authorized database
operator can enable it for a profiling window by adding it to the server setting:

```text
shared_preload_libraries = 'pg_stat_statements'
```

Preserve any libraries already present in that comma-separated setting. Restart the
PostgreSQL server, then install the extension in only the database being profiled:

```sql
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
```

The baseline returns query IDs, calls, rows, execution/plan time, and block counters;
it never returns query text. Record the `statistics_reset_at` context with results.
PostgreSQL statistics accumulate across changing traffic and cache conditions, so a
measurement without its reset context is not reproducible. Do not casually call
`pg_stat_statements_reset()` or reset production statistics: doing so destroys useful
operational history and may disrupt other monitoring. If a clean window is necessary,
coordinate it with the database owner and record the exact reset time.

To disable the diagnostic cleanly, stop collection, remove the extension from the
profiled database with `DROP EXTENSION pg_stat_statements`, remove it from
`shared_preload_libraries` while retaining any other entries, and restart PostgreSQL.
Dropping the extension discards its collected query statistics. Do not add either the
enable or disable operation to product migrations.

## Representative plans

Run plans only on a disposable or explicitly approved database that contains the same
dataset as the storage report. Do not retype the statement: compile it. The operator
helper renders the four representative reads from the same code the request path builds
them with, so the statement being explained is the statement the product issues, and a
later regression check has something to compare against. It opens no connection and
needs no `DATABASE_URL`:

```bash
make -s db-compile-statements                                     # all four shapes
make -s db-compile-statements COMPILE_ARGS='--shape dense-run'    # one of them
```

The shapes are `dense-run` (`GET /api/runs/{run_id}/data`), `comparison`
(`POST /api/runs/compare`), `run-list` (`GET /api/runs`), and `raw-job-read` (the
ingestion normalize step's read of one job's raw rows). Pass `-s`, or `make` echoes its
own recipe line into the output.

That listing is the form to paste into evidence. It names the request each statement
serves and the functions that build it, lists the bind parameter names, and renders
every bound value as a placeholder, so it carries no workspace identifier, no run
identifier, and no bound number.

`--script explain` turns one shape into a runnable psql script instead. Private
identifiers are `\prompt`ed for, so they are typed at the keyboard and never reach the
file, the shell history, or saved evidence; the remaining binds are the request knobs
the statement was compiled for, and the script sets them, because a plan captured with
different ones is not the plan being recorded. The script captures a first execution and
an immediate repeat in one session:

```bash
make -s db-compile-statements \
  COMPILE_ARGS='--shape dense-run --script explain --max-points 1000' \
  > /tmp/fermplot-dense-run.sql
PGSERVICE=fermplot_perf psql -X -v ON_ERROR_STOP=1 -f /tmp/fermplot-dense-run.sql
rm /tmp/fermplot-dense-run.sql
```

The comparison shape takes its run count from `--run-count` and prompts once per run, in
the order the prompts appear; the run list takes `--limit`, `--offset`, `--sort` and
`--order`:

```bash
make -s db-compile-statements \
  COMPILE_ARGS='--shape comparison --script explain --run-count 12' \
  > /tmp/fermplot-comparison.sql
make -s db-compile-statements \
  COMPILE_ARGS='--shape run-list --script explain --limit 50 --offset 0' \
  > /tmp/fermplot-run-list.sql
```

The script is operator input, not evidence: record the plans and the listing, never the
script. `ANALYZE` executes the statement; keep representative write plans inside a
rollback-only transaction or use the isolated ingestion benchmark. Report planning and
execution time, returned rows, loops, shared/temp blocks, WAL, and the relevant
relation/index names, label the order of the two executions, and retain the
statistics-reset context. Do not infer HTTP serialization or network performance from
the database execution time.

PostgreSQL 16 does not support PostgreSQL 17's `EXPLAIN ... SERIALIZE`. For a rough
output-conversion boundary, stream a representative read through `COPY` and discard
the client output. Keep connection secrets out of process arguments by creating these
two local, untracked files outside the checkout (replace every `<...>` value):

```ini
# ~/.pg_service.conf
[fermplot_perf]
host=<database-host>
port=<database-port>
dbname=<database-name>
user=<database-role>
passfile=/absolute/path/to/fermplot-perf.pgpass
```

```text
# /absolute/path/to/fermplot-perf.pgpass
<database-host>:<database-port>:<database-name>:<database-role>:<password>
```

Restrict the password file before connecting (`chmod 600
/absolute/path/to/fermplot-perf.pgpass`). The service file contains no password, but
it is local operator configuration and must also remain untracked. Invoke `psql`
through the non-secret service name and enter private identifiers only at the script's
prompts, so they are never retained in shell history or evidence:

```bash
make -s db-compile-statements \
  COMPILE_ARGS='--shape dense-run --script copy --max-points 1000' \
  > /tmp/fermplot-dense-copy.sql
time PGSERVICE=fermplot_perf psql -X -v ON_ERROR_STOP=1 \
  -f /tmp/fermplot-dense-copy.sql >/dev/null
rm /tmp/fermplot-dense-copy.sql
```

`--script copy` wraps the same compiled selection in `COPY (...) TO STDOUT`, so the
streamed rows are the rows the endpoint would have returned. The prompts still read from
the terminal with output redirected, though the prompt text goes to the sink with
everything else; type the identifiers in the order the script lists them.

Time the command externally and compare it with the database plan. This measures
PostgreSQL output conversion plus the server/application-client boundary; it is not a
measurement of HTTP JSON encoding, proxy behavior, browser receipt, or real network
transfer. Use application and proxy/client timing for those boundaries.

## Scope and safety

Keep full-corpus benchmarks out of CI. CI exercises the command and timing contracts
against bounded fixtures; operators collect representative evidence explicitly. WAL
delta and relation growth belong in an isolated ingestion harness, not production
request instrumentation, because sampling them on every write would add work to the
path being measured.

## Application timing boundaries

Request timing is disabled by default. Set `PERFORMANCE_TIMING_ENABLED=true` only for
a bounded profiling window. Each `http_performance` log record contains the HTTP
method, matched route template, status, response bytes, time to ASGI response start,
time awaiting ASGI body sends, total ASGI time, a framework/encoding residual, and
named endpoint phases. Dense run data, run comparison, and the run list expose
`db_fetch`, `python_transform`, and `response_model_validation` phases with aggregate
row/series/point counts.

The residual is time to response start that was not assigned to a named endpoint
phase. It includes dependency resolution, uninstrumented endpoint work, FastAPI's
second response-model pass, and JSON encoding; it is deliberately not presented as a
pure encoding measurement. `asgi_body_send_ms` is time the application awaited its
ASGI server, not client transfer time. Measure proxy and client receipt separately for
actual network transfer.

Timing logs never include raw URLs, query strings, workspace/run/object IDs,
filenames, request or response bodies, measurement values, statement text, or bound
values. The route is the registered template, such as `/api/runs/{run_id}/data`.
Ingestion job step details always retain elapsed seconds and numeric row counters. When
`PERFORMANCE_TIMING_ENABLED=true`, they also include Linux current RSS from
`/proc/self/statm` when available and process RSS high-water from `getrusage`. The
latter reports bytes on macOS and KiB on Linux, and the instrumentation normalizes both
to bytes while recording the source convention.

Capture write amplification around one isolated workload with explicit guarded test
DSNs. The harness refuses development/product database names, replaces ambient runtime
DSNs in the child, and omits the command, target, and LSNs from its JSON report:

```bash
cd backend
TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test' \
TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL" \
uv run python -m scripts.performance.database_delta -- <one bounded command>
```

It reports WAL bytes, whole-database growth, and changed relation allocations. Run it
against one pre-migrated disposable database; the child command's own output is not
redacted by the harness and remains the operator's responsibility.
