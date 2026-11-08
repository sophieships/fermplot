# Ingestion worker liveness and audit contention

The attempt token protects publication; it does not bound elapsed attempt time.
The worker engine has a 15-minute idle-in-transaction timeout and a 30-minute
statement timeout. A live transaction issuing short statements can exceed both.
The reaper deliberately skips that transaction's `FOR KEY SHARE` job lock, so an
expired lease is not evidence that a second worker can safely take over.

Ingestion or screening lease-renewal exceptions and ingestion-loop rollback failures
log at critical level and immediately end the worker process with exit code 70.
The supervisor restart and fenced lease reaping recover the interrupted job.

## Read-only diagnosis

With the operator's `DATABASE_URL` configured, run:

```sh
make db-worker-diagnostics WORKER_DIAGNOSTIC_ARGS='--warning-seconds 1800'
```

The command uses a read-only transaction, a five-second statement timeout and a
500-millisecond lock timeout. It does not claim jobs, renew leases, cancel queries,
terminate sessions or change retry state. The JSON report contains:

- Running leased jobs, their current step, claim age, heartbeat age and expiry.
  Age starts at `claimed_at`, not the first attempt's `started_at`.
- Worker backend PIDs and backend/transaction/query start times, state, transaction
  age, wait events and blocking PIDs. The warning threshold is an operator signal,
  not a newly enforced attempt deadline.
- Blocked audit INSERTs and which blocking backends have locks on
  `audit_chain_head`. These are contention candidates: touching that relation does
  not alone prove that its row is the particular lock being waited on.

It omits connection targets, credentials, SQL text, bound values, source filenames
and file contents. `full_activity_visibility=false` means the role can see its own
sessions but may not see other roles' transaction/query state. Use an authorized
role with `pg_read_all_stats` for a complete cross-role report.

Take another report after at least two normal polling intervals. A stable PID,
backend start and transaction start with advancing query start times identifies a
transaction that remains alive across short statements. If it is old while a lease
is expired, investigate the worker process and its logs. The current schema does
not record the scientific backend PID against the attempt token, so this report
cannot claim an exact job-to-backend association. `lease_owner` identifies the
worker, while PID plus backend start identifies the database session.

Before recovery, distinguish a legitimately long run from a worker that has stopped
making progress. A supervisor stop can wait for the active attempt rather than
interrupt it; confirm that the scientific transaction actually ends. Once the
connection ends, PostgreSQL rolls back its unpublished work and the normal reaper
can requeue it. Verify the recovered job and run revision afterward. Never set a
live attempt to `pending` manually or clear its lease to make it claimable.

## Bounded attempt and cancellation design

This is a proposed implementation contract, not behavior added by the diagnostic
command. A follow-up implementation needs all of these pieces together:

1. At claim, persist an absolute `attempt_deadline_at` with `claimed_at` and the
   new attempt token. Heartbeats must not extend that deadline. Choose the budget
   from measured source sizes and parser/curation costs; neither the idle timeout
   nor the statement timeout is a suitable elapsed-time budget by itself.
2. Associate the scientific database session with its job ID, token, backend PID
   and backend start time before scientific writes. A PID alone is unsafe because
   PostgreSQL can reuse it. An independent watchdog needs this durable identity,
   rather than guessing from the latest query or worker name.
3. On expiry, mark cancellation requested using a token-fenced control write.
   Terminal publication must reject that state as well as a lost/expired lease.
   Keep the job unclaimable while its scientific transaction still exists.
   The reaper must route cancellation-requested attempts to fenced finalization,
   never to ordinary retry, even after that transaction ends.
4. Check cancellation and the absolute deadline between bounded parse/write
   batches and before publication. Bound batch size so pure-Python loops do not
   defer the check indefinitely. An independent watchdog must also cover code
   that never reaches another cooperative check.
5. The watchdog first requests cancellation of the matching backend. A query
   cancellation alone is insufficient: application code could catch it and issue
   another short statement. After a separately bounded grace period, termination
   of that same PID/backend-start/token association is the escalation that ends
   the transaction. Recheck the identity before each action.
6. After the transaction has ended, write a terminal deadline/cancellation cause
   under the attempt fence and clear ownership. Record the failure after releasing
   scientific/audit locks. Automatic retry versus operator repair for that cause
   must be an explicit registry decision; do not silently inherit a generic retry.

Acceptance needs a worker issuing short statements beyond its deadline, a stalled
Python loop, cancellation caught by the task, a reclaimed token, PID reuse, and a
watchdog restart. Prove bounded transaction release, no stale publication, one
terminal outcome, and no reassignment before release. These cases complement the
crash suite; a crash already ends the connection and does not exercise this gap.

## Measure before changing the audit chain

The global chain-head row is held from the first audit append until transaction
end. A worker writes its start audit event before its scientific pipeline, so other
audited writers can wait for an entire ingestion transaction, not merely for the
hash calculation. Independent lease/progress writes do not release that lock.

The repeatable benchmark uses the real ingestion pipeline, lease/progress code,
audit INSERT helper and PostgreSQL hash-chain trigger. Each writer has a separate
run, source, job and database session. It records SQL audit-INSERT latency and
samples blocked audit INSERTs every 25 ms. Only explicit, validated test DSNs are
accepted; the command refuses a database containing active jobs.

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

Recorded results and their hardware/workload limits are in
[the audit contention measurement](../performance/audit-contention.md). Keep the
current chain until a proposed alternative is compared against those costs and
proves equivalent append-only ordering, idempotency and verification semantics.
No audit-chain redesign or production cancellation is included here.

## Upload cleanup and mail failures

```sql
SELECT * FROM audit_logs
WHERE (target_type = 'upload' AND after_json->>'outcome' = 'cleanup_failed')
   OR after_json->>'notification' = 'failed';
```

## A dead background thread ends the worker (2026-11-08)

Decided for #1943. The ingestion worker process (`python -m app.workers`) and the export
worker (`python -m app.workers.export_runtime`) install one `threading.excepthook`: an
exception that escapes any thread logs at critical level with the thread's name and
traceback and ends the process with exit code 70, the code a failed lease renewal already
uses. Compose's `restart: unless-stopped` starts a fresh process; lease reaping and
`expire_lost_attempts` recover the interrupted work, and the export worker registers anew.
This covers the screening, session-purge and reservation-sweep threads and the export
worker heartbeat. A loop that can recover from one failed iteration logs and continues:
the purge and sweep retry database and storage errors on their next interval, screening
rolls back a failed attempt, and the export heartbeat retries a database error on its
next beat. Only an unexpected exception, such as a failed rollback, ends the process.
