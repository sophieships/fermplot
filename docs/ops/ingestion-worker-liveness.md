# Ingestion worker liveness and audit contention

Ingestion runs as the `ingestion` kind of the shared job loop
([job contract](../contracts/jobs.md)). Its queue state is the `jobs` row with the
generation's id. The lease token protects publication; it does not bound elapsed
attempt time, because the ingestion kind sets no SQL or wall deadline. Each claim runs
on its own worker engine, with a 15-minute idle-in-transaction timeout and a 30-minute
statement timeout. A live transaction issuing short statements can exceed both. The
reaper deliberately skips that transaction's `FOR KEY SHARE` lock on the `jobs` row, so
an expired lease is not evidence that a second worker can safely take over.

A heartbeat that fails on a database error ends the worker process with exit code 70,
and the reaper requeues its job once the lease runs out. A heartbeat that finds the job
row held by another transaction, such as the attempt's own publication, skips that beat.
A heartbeat the database refuses
does not stop the attempt at once. If another claim replaced its token, the attempt
stops at its next fenced write. If its lease ran out and no claim replaced it, the
attempt runs to the end and publication refuses it. Neither failure ends the worker
process.

## Read-only diagnosis

With the operator's `DATABASE_URL` configured, run:

```sh
make db-worker-diagnostics WORKER_DIAGNOSTIC_ARGS='--warning-seconds 1800'
```

The command uses a read-only transaction, a five-second statement timeout and a
500-millisecond lock timeout. It does not claim jobs, renew leases, cancel queries,
terminate sessions or change retry state. The JSON report contains:

- Running ingestion jobs (`jobs` rows of kind `ingestion` in `running`), the
  generation's current step, the attempt count, the lease owner, claim age and lease
  expiry. Age starts at the job's `claimed_at`, not the first attempt's `started_at`.
  The report is `report_version` 2.
- Worker backend PIDs and backend/transaction/query start times, state, transaction
  age, wait events and blocking PIDs. The warning threshold is an operator signal,
  not a newly enforced attempt deadline.
- Blocked audit INSERTs and the PIDs blocking them.

It omits connection targets, credentials, SQL text, bound values, source filenames
and file contents. `full_activity_visibility=false` means the role can see its own
sessions but may not see other roles' transaction/query state. Use an authorized
role with `pg_read_all_stats` for a complete cross-role report.

Take another report after at least two normal polling intervals. A stable PID,
backend start and transaction start with advancing query start times identifies a
transaction that remains alive across short statements. If it is old while a lease
is expired, investigate the worker process and its logs. The ingestion kind does not
register its scientific backend on the job (`jobs.backend_pid` stays null), so this
report cannot claim an exact job-to-backend association. `lease_owner` identifies the
worker process, while PID plus backend start identifies the database session.

Before recovery, distinguish a legitimately long run from a worker that has stopped
making progress. A supervisor stop can wait for the active attempt rather than
interrupt it; confirm that the scientific transaction actually ends. Once the
connection ends, PostgreSQL rolls back its unpublished work and the normal reaper
can requeue it. Verify the recovered job and run revision afterward. Never set a
live job to `queued` or a generation to `pending` manually, or clear a lease to make it
claimable; the jobs guard refuses the first and the agreement trigger the second.

## Bounding an ingestion attempt

The shared job loop already has what a bounded attempt needs: a SQL and a wall deadline
fixed at the claim and never renewed, a registered science backend that the watch
cancels and then terminates, cancellation seen at the next heartbeat, and a reaper that
fails a job past its wall deadline only once its backend is gone
([job contract](../contracts/jobs.md)). The ingestion kind uses none of them yet. To
bound it:

1. Choose `sql_deadline_seconds` and `wall_deadline_seconds` for the ingestion family
   from measured source sizes and parser and curation costs. Neither worker session
   timeout is a suitable elapsed-time budget by itself.
2. Register the claim's scientific backend before its first scientific write, so the
   watch and the reaper can end that session and no other.
3. Decide in the retry registry whether `deadline_exceeded` is retried or waits for an
   operator, and give it a public message.
4. Prove it with a worker issuing short statements past its deadline, a stalled Python
   loop, a reclaimed token and a worker restart: bounded transaction release, no stale
   publication, one terminal outcome and no reassignment before release.

## Measure audit contention

The repeatable benchmark uses the real ingestion pipeline, lease/progress code and
audit INSERT helper. Each writer has a separate run, source, job and database session. It records SQL audit-INSERT latency and
samples blocked audit INSERTs every 25 ms. Only explicit, validated test DSNs are
accepted; the command refuses a database containing active ingestion jobs.

```sh
# Set both explicit test DSNs before these commands.
make test-db-reset
make test-db-migrate
make audit-contention-benchmark \
  AUDIT_BENCHMARK_ARGS='--rows 1000 10000 --writers 1 2 4 --output /tmp/audit-contention.json'
```

The benchmark retains its synthetic rows in the disposable database for inspection.
Reset that database with the guarded target when finished. It caps source rows at
10,000 and writers at four. A benchmark failure is an error, not a success result
with missing samples. The report includes table/index footprints and PostgreSQL
and client-platform metadata; it never includes a DSN.

The 2026-09-05 results and their hardware/workload limits are in
[the audit contention measurement](../performance/audit-contention.md).

## Upload cleanup and mail failures

```sql
SELECT * FROM audit_logs
WHERE (target_type = 'upload' AND after_json->>'outcome' = 'cleanup_failed')
   OR after_json->>'notification' = 'failed';
```

## A dead background thread ends the worker (2026-11-08)

Decided for #1943. The worker process (`python -m app.workers`) installs one
`threading.excepthook`: an exception that escapes any thread logs at critical level with
the thread's name and traceback and ends the process with exit code 70. Compose's `restart: unless-stopped` starts a fresh process,
and lease reaping recovers the interrupted work. This covers the session-purge and
reservation-sweep threads, each job kind's loop and watch threads (ingestion's
included), and the job reaper. A
loop that can recover from one failed iteration logs and continues: the purge and sweep
retry database and storage errors on their next interval, a job loop retries a database
fault after its poll, and the reaper retries any failed pass after
`JOB_REAPER_INTERVAL_SECONDS`. Only an unexpected exception, such as a failed rollback,
ends the process.
