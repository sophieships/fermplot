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
dataset as the storage report. Use literal identifiers solely in the local `psql`
session; redact them from saved evidence. Capture both a first execution and a warmed
execution, label their order, and retain the statistics-reset context:

```sql
EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON)
SELECT ...
FROM ...
WHERE workspace_id = '<workspace>' AND run_id = '<run>';
```

Use the real SQL shape for dense run data, a 12-run comparison, a runs summary/list,
and ingestion-related reads. `ANALYZE` executes the statement; keep representative
write plans inside a rollback-only transaction or use the isolated ingestion
benchmark. Report planning and execution time, returned rows, loops, shared/temp
blocks, WAL, and the relevant relation/index names. Do not infer HTTP serialization or
network performance from the database execution time.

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
through the non-secret service name; enter private identifiers only in the unsaved
here-document and do not retain them in shell history or evidence:

```bash
time PGSERVICE=fermplot_perf psql -X -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
COPY (
  SELECT ... FROM ...
  WHERE workspace_id = '<private-workspace-uuid>'
    AND run_id = '<private-run-uuid>'
) TO STDOUT;
SQL
```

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
