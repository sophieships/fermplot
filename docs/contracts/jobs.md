# Job Contract

**Related contracts:** [conventions](conventions.md),
[state machine inventory](state-machine-inventory.md),
[workspace writer inventory](workspace-writer-inventory.md)

A job is one piece of background work a command asked for. Every job is one row of
`jobs`, whatever its kind. `app/models/jobs.py` holds the table,
`app/services/jobs.py` the request side (enqueue, cancel, read),
`app/workers/job_queue.py` the worker side (claim, heartbeat, finish, release, reap) and
`app/workers/job_backends.py` a claim's scientific backend (register, stop, checkpoint).
`app/workers/job_kinds.py` registers what each kind runs and its limits, and
`app/workers/job_loop.py` runs each kind on a worker thread. The kinds are artifact
materialization ([artifacts](artifacts.md), "Typed asynchronous materialization"),
scalar response jobs and response previews
([scientific response jobs](scientific-response-jobs.md)), ingestion
([ingestion worker](ingestion-worker.md)), and staged table matching after source profile
approval ([source profiles](source-profiles.md#approving)).

## The row

- `kind` names the registered kind. `payload` holds the arguments of a kind that has no
  subject row. A kind with a subject row keys it by the job's `id`. The payload also
  stores the server's `request_id` when an HTTP request queued the job.
- `enqueue_order` is the queue position, from a sequence. Creation time does not order
  the queue, because every job of one command shares it.
- `attempt_count` counts claims and `max_attempts` bounds them. An attempt is not a row:
  each claim issues a fresh `lease_token`.
- `run_after` is the earliest time a claim may take the job.
- `dedupe_key` names the work. A workspace holds at most one `queued` or `running` job
  of a kind with the same key; a second enqueue answers `409 job_already_live` with the
  holder's id. Once the holder ends, the key is free again.
- The job records the principal and credential that asked for it.
- `control_revision` advances by one on each state change and when cancellation is
  requested. Heartbeats do not touch it.

## A job exists exactly when its receipt does

`enqueue` and `enqueue_many` write on the command's transaction and never commit. The
job names the command's receipt, and that reference is checked at commit, so the job and
the receipt commit together or neither exists. A job goes when its receipt goes.
A job enqueued outside a command has no receipt: `enqueue_unreceipted` writes it for the
caller's principal on the caller's transaction. A response preview is always such a job,
and the reaper deletes its ended jobs. Ingestion that a service or an operator's host
command queues is too; its ended jobs stay.

## Initiating authority

Only a receipted response job may carry the system credential. Its batch has
admission kind `system`, which the database reserves for the system principal.
Response workers check the active workspace and identity with plain reads when
resolving, preparing, storing and publishing the job. Deactivating the identity refuses new
admissions and makes a queued system job fail with `authority_revoked`.
Other job kinds keep their existing initiating authority.

## States

A job is `queued`, `running`, `succeeded`, `failed` or `cancelled`; the last three are
terminal. `JOB` in `app/core/job_status.py` declares the moves:

| From | To | Who | When |
| --- | --- | --- | --- |
| `queued` | `running` | worker | a claim |
| `queued` | `cancelled` | command | cancellation of a job no one runs |
| `running` | `queued` | worker | a retryable failure or a lapsed lease, while attempts remain |
| `running` | `succeeded` | worker | the kind published its result |
| `running` | `failed` | worker | a failure that is not retried, the attempt limit, a passed deadline |
| `running` | `cancelled` | worker | the claim ended after cancellation was requested |

The guard trigger `fermplot_guard_job` refuses every other pair, for any writer. It also
refuses a changed identity, a claim that does not add exactly one attempt, a
`control_revision` that does not advance by exactly one with the change, a cancel request
rewritten, a lease token, owner, claim time or deadline changed during a claim, and a
lease moved back. A terminal job accepts one change: clearing its registered backend.

CHECK constraints keep the row coherent: the lease columns are set exactly while the job
is `running`, a `queued` job has no registered backend and no cancel request, a terminal
job has its finish time, and only a `failed` job has an error code.

## Cancellation

Response and artifact materialization cancel commands require `If-Match` with the current
job control ETag from the job read. They return `428 precondition_required` for a missing
header and `412 precondition_failed` for a stale ETag. Both return `200` with a
reference-only receipt that carries the job's current `control_revision`. A finished job
or a job with a cancel request stays unchanged and leaves no new audit entry.

Cancelling a `queued` job ends it immediately. Cancelling a `running` job sets
`cancel_requested_at` and advances the control revision. The owner sees the request on
its next heartbeat, and the job then ends `cancelled`. A job with the marker never
succeeds. A retry with the original idempotency key and precondition returns the original
receipt under the [shared key rules](conventions.md#idempotency-keys-2026-11-22).

## The lease token fences every worker write

A claim sets a new `lease_token`, and the heartbeat, the backend registration, `finish`
and `release` all name it. After the job is requeued or claimed again the old token
matches no row, so a superseded owner writes nothing: `heartbeat` answers `lease_lost`,
and `finish` and `release` return nothing.

Those writes lock the job row `FOR NO KEY UPDATE`, and `reap` locks the rows it takes
`FOR UPDATE SKIP LOCKED`. A claim whose science transaction holds `FOR KEY SHARE` on its
own job row therefore still renews its lease, while `reap` skips the job until that
transaction ends. Ingestion holds that lock for the whole attempt.

A claim also fixes the job's SQL and wall deadlines from the kind's policy. They are never
renewed. A kind may set neither; ingestion sets none, so only its lease and the worker
session's own timeouts bound a claim of it. `finish` refuses `succeeded` once the lease or
the wall deadline has run out. A kind publishes its final result in the same transaction
as `finish`. A kind that publishes along the way calls `publishable` in each transaction
before writing. Both checks read the database clock and lock the job row until the
commit. `reap` cannot end the job during that transaction.

## Slots

A job holds one of its workspace's slots while it is `running` or while a backend is
registered for it. A kind sets how many jobs of its slot pool one workspace may run at
once; kinds that name the same pool share the limit.

A claim tries workspaces in the order of their oldest due job. Under the workspace's
control row lock it counts the pool's held slots, then takes the workspace's oldest due
job. A workspace at its limit is passed over and does not hold the others back.

A kind registers the database backend that runs its science. A job that ends, or whose
lease lapses, while that backend may still be running keeps the backend registered and so
keeps its slot. `reap` terminates the backend and frees the slot only once the backend is
confirmed gone. A lapsed lease returns the job to the queue only then.

## Reaping

`reap` is the one recovery pass. It takes `running` jobs whose lease or wall deadline has
run out and jobs that ended with a backend still registered:

- cancellation was requested: `cancelled`;
- the lease lapsed before the wall deadline and attempts remain: `queued`, once the
  backend is gone;
- the lease lapsed at the attempt limit: `failed` with `lease_expired`;
- the wall deadline passed and the kind's policy retries it: `queued` once the backend
  is gone and while attempts remain;
- any other passed wall deadline: `failed` with `deadline_exceeded`.

A job past its SQL deadline with a backend still open has that backend cancelled, then
terminated after the grace period; the job stays with its owner. A body that sees its
registered read cancelled or terminated once the SQL deadline has passed, by the database
clock, ends the claim with `sql_deadline_exceeded`, which no kind retries. A lock or
statement timeout after the read closed, as in publication, keeps its own code.

## The worker loop

The worker starts one thread per registered kind (`KindLoop`). The thread claims one job
at a time and calls the kind's body in the worker process, with a watch thread beside it.
The body and its watch use the stored request ID in their logs until the claim ends.

- The body finishes in the same transaction as its final publication and returns, or raises
  `JobRefused` with its failure code. The loop then calls `release` with that code.
  Ingestion can end its claim in the transaction that records its failure. Its failure
  envelope and the job's new state commit together.
- The watch renews the lease every heartbeat interval. A refusal (`cancelled`,
  `lease_lost`, `lease_expired`, `deadline_exceeded`) sets the body's stop event and
  becomes the code of a body that did not publish.
- When the worker stops, the watch refuses with `worker_stopped` unless the kind sets
  `finishes_on_stop`. A kind that lists `worker_stopped` as retryable returns to the queue.
- On refusal, the watch immediately cancels the registered backend's statement.
  If the body keeps running, the watch tries to terminate the backend after five seconds.
  It retries every five seconds until it confirms the backend is gone or the body returns.
- Once the lease or the wall deadline has run out by the database clock, `release` ends
  the job as `reap` would: the bound that ran out first replaces the body's code. A lapsed
  lease can requeue the job whatever the kind lists. A passed wall deadline follows the
  kind's deadline retry policy.
- A body still running one grace period after its wall deadline ends the worker process
  with exit code 70, and the reaper of the restarted worker recovers the job. A kind with
  no wall deadline has no such timer; its worker process ends with exit code 70 when the
  watch has not returned ten seconds after the body.
- The reaper thread calls `reap` every pass, on its own connection, after its sweep of
  expired preparation admissions and ended preview jobs. It leaves the claims the loops
  of its own process are running.
- A loop that finds no job waits its kind's poll interval, or less when it is woken
  (`job_wake.py`). An enqueue wakes a kind with `wake_on_commit` in its own transaction:
  PostgreSQL delivers the `NOTIFY` on commit and drops it on rollback. Each worker has
  one wake thread listening on its own connection. A wake lost while that connection is
  down leaves the job to the next poll; the thread reconnects and then wakes every loop
  once. Ingestion is the kind whose enqueue sends a wake.

Each worker transaction goes through `transact` (`job_queue.py`), which runs it with the
command statement and lock timeouts and commits it. A timeout skips that heartbeat or
loop pass; the lease bounds what a missed heartbeat can cost. A kind that sets
`heartbeat_failure_exits`, as ingestion does, ends the worker process with exit code 70 on
a heartbeat that fails, and its heartbeat skips a beat that finds the job row held by
another transaction, since the claim's own publication holds it from `finish` to its
commit.

A kind may say it is disabled; a claim then takes none of its jobs, and they wait
`queued`. A kind may configure its policy and body from the environment when the worker
starts, and a setting it refuses stops the worker from starting.

A kind may register four hooks. `admit` runs in the claim's transaction with the locked
job and may refuse it; the claim then tries the workspace's next due job, up to 16 of
them. `claimed` runs in the claim's transaction with the job it moved to `running`.
`release` runs in the transaction that frees the job's slot. `settled` runs in the
transaction that requeues, fails or cancels a claimed job, with the code the claim ended
with. A kind's retryable codes may be any container, so ingestion's retry registry
decides them. A kind names its poll interval and may name the environment variable that changes
it.
