# Ingestion worker liveness and audit contention

Ingestion runs as the `ingestion` kind of the shared job loop
([response jobs contract](../contracts/scientific-response-jobs.md#job-execution-leases-and-fencing)). Its queue state is the `jobs` row with the
generation's id. The lease token protects the transaction that saves ingestion results.
The token does not limit elapsed attempt time, because ingestion sets no SQL or wall
deadline. Each claim runs on its own worker engine with a 15-minute idle-in-transaction
timeout and a 30-minute statement timeout. A live transaction issuing short statements
can exceed both.

The reaper deliberately skips the transaction's `FOR KEY SHARE` lock on the `jobs` row.
An expired lease alone does not show that a second worker can safely take over.

A heartbeat that fails on a database error ends the worker process with exit code 70.
The reaper requeues its job once the lease runs out. The worker skips a heartbeat when
another transaction holds the job row, including when the attempt saves its own results.

A database refusal of a heartbeat does not stop the attempt immediately. If another
claim replaced the token, the attempt stops at its next write guarded by the token.
If the lease ran out without a replacement claim, the attempt runs to the end. The
check that guards saving the results then refuses the attempt. Neither failure ends
the worker process.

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
transaction that remains alive across short statements. If the transaction is old and a
lease has expired, investigate the worker process and its logs. The ingestion kind does not
register its scientific backend on the job (`jobs.backend_pid` stays null), so this
report cannot claim an exact job-to-backend association. `lease_owner` identifies the
worker process, while PID plus backend start identifies the database session.

Before recovery, distinguish a legitimately long run from a worker that has stopped
making progress. A supervisor stop can wait for the active attempt rather than
interrupt it; confirm that the scientific transaction actually ends. Once the
connection ends, PostgreSQL rolls back its unpublished work and the normal reaper
can requeue it. Verify the recovered job and run revision afterward.

Never manually set a live job to `queued` or a generation to `pending`, or clear a lease
to make it claimable. The jobs guard refuses the first. The agreement trigger refuses
the second.

## Bounding an ingestion attempt

The shared job loop already has what a bounded attempt needs. It sets a SQL deadline and
a wall deadline at the claim and never renews them. The watch thread cancels and then
terminates the registered science backend. The next heartbeat detects a cancellation.
The reaper fails a job past its wall deadline only once its backend is gone
([response jobs contract](../contracts/scientific-response-jobs.md#job-execution-leases-and-fencing)). The ingestion kind uses none of them yet.

Neither worker session timeout sets a suitable elapsed-time budget by itself. Backend
registration lets the watch thread and the reaper end that session and no other
session. Step 2 needs it.

1. Choose `sql_deadline_seconds` and `wall_deadline_seconds` for ingestion from measured source sizes and parser and curation costs.
2. Register the claim's scientific backend before its first scientific write.
3. Decide in the retry registry whether the worker retries `deadline_exceeded` or waits for an operator.
4. Give that code a public message.

Test with a worker issuing short statements past its deadline, a stalled Python loop,
a reclaimed token and a worker restart. Check that the transaction releases within its
limit and that no stale attempt saves results. Check for one terminal outcome and no
reassignment before release.

## Measure audit contention

The repeatable benchmark uses the real ingestion pipeline, lease/progress code and
audit INSERT helper. Each writer has a separate run, source, job and database session. It records SQL audit-INSERT latency and
samples blocked audit INSERTs every 25 ms. The command accepts only explicit, validated
test DSNs. It refuses a database containing active ingestion jobs.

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

## A dead background thread ends the worker

Decision date 2026-11-08, from #1943. The worker process (`python -m app.workers`)
installs one `threading.excepthook`. When an exception escapes any thread, the hook
logs the thread name and traceback at critical level. It ends the process with exit
code 70. Compose's `restart: unless-stopped` starts a fresh process. Lease reaping
recovers the interrupted work.

The hook covers the session purge and reservation cleanup (`reservation-sweep`) threads, each job kind's
loop and watch threads (including ingestion), and the job reaper. A loop that can
recover from one failed pass logs the error and continues. The session purge and
reservation cleanup retry database and storage errors at their next interval. A job
loop retries a database fault after its poll. The reaper retries any failed pass after
`JOB_REAPER_INTERVAL_SECONDS`. Only an unexpected exception, such as a failed rollback,
ends the process.
