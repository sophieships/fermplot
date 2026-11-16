# Job Contract

**Related contracts:** [conventions](conventions.md),
[state machine inventory](state-machine-inventory.md),
[workspace writer inventory](workspace-writer-inventory.md)

A job is one piece of background work a command asked for. Every job is one row of
`jobs`, whatever its kind. `app/models/jobs.py` holds the table,
`app/services/jobs.py` the request side (enqueue, cancel, read) and
`app/workers/job_queue.py` the worker side (claim, heartbeat, finish, release, reap).
`app/workers/job_kinds.py` registers what each kind runs and its limits. No product
kind uses the table yet; response jobs, artifact materialization and ingestion keep
their own tables until each moves here.

## The row

- `kind` names the registered kind. `payload` holds the arguments of a kind that has no
  subject row; a kind with a subject row keys it by the job's `id`.
- `enqueue_order` is the queue position, from a sequence. Creation time does not order
  the queue, because every job of one command shares it.
- `attempt_count` counts claims and `max_attempts` bounds them. An attempt is not a row:
  each claim issues a fresh `lease_token`.
- `run_after` is the earliest time a claim may take the job.
- `dedupe_key` names the work. A workspace holds at most one `queued` or `running` job
  of a kind with the same key; a second enqueue answers `409 job_already_live` with the
  holder's id. Once the holder ends, the key is free again.
- The job records the principal and credential that asked for it, as response jobs do.
- `control_revision` advances by one on each state change and when cancellation is
  requested. Heartbeats do not touch it.

## A job exists exactly when its receipt does

`enqueue` and `enqueue_many` write on the command's transaction and never commit. The
job names the command's receipt, and that reference is checked at commit, so the job and
the receipt commit together or neither exists. A job goes when its receipt goes.
A job enqueued outside a command has no receipt.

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

Cancelling a `running` job only sets `cancel_requested_at`. The owner sees it on its next
heartbeat, and the job then ends `cancelled`; a job with the marker never succeeds.

## The lease token fences every worker write

A claim sets a new `lease_token`, and the heartbeat, the backend registration, `finish`
and `release` all name it. After the job is requeued or claimed again the old token
matches no row, so a superseded owner writes nothing: `heartbeat` answers `lease_lost`,
and `finish` and `release` return nothing.

A claim also fixes the job's SQL and wall deadlines from the kind's policy. They are never
renewed. `finish` refuses `succeeded` once the lease or the wall deadline has run out,
and the kind publishes its result in the same transaction as `finish`, so a result is
never published under a lost lease.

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
- the wall deadline passed: `failed` with `deadline_exceeded`.

A job past its SQL deadline with a backend still open has that backend cancelled, then
terminated after the grace period; the job stays with its owner.
