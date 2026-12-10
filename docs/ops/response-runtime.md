# Response, preview and artifact jobs in the worker

The `worker` compose service (`python -m app.workers`) runs scientific jobs beside
ingestion (`workers/job_threads.py`). Response jobs, artifact materializations and response
previews each have a loop thread. Each thread claims one job at a time and runs its body
in the worker process. The `jobs` table holds all three kinds. They use the same loop
code as every other job kind (`docs/contracts/scientific-response-jobs.md`).

A fourth thread, the reaper, recovers jobs that no loop in this process is running.
It also deletes ended preview jobs and expired preparation admissions. A fifth thread
listens for wake signals from committed transactions, including catalog writes and plan
activations. The system recompute thread checks for stale results at startup, on either
wake and every 30 seconds. SIGTERM stops all of them
with ingestion.

## What it needs

- The same `DATABASE_URL` as the API, and a shared `/app/storage` parent containing
  `UPLOAD_STORAGE_DIR` and its sibling retained-file exclusion lock. The measured upload
  device identity identifies the retained capacity row. A service that sees a
  different device cannot pass the admission check. The API, worker and operator
  commands run in Linux containers. Those containers share this parent. macOS processes
  must not share a configured capacity row with those services.
- An active registered pilot plan (`docs/ops/pilot-catalogue.md`), otherwise recompute
  admission refuses with `pilot_plan_inactive`. The `recompute` field on
  `GET /api/catalogue-status` reports pending work and plan or identity
  refusals that block the recompute pass.
- Connection budget: eighteen unpooled connections beside the worker's pool. Each job
  thread holds its loop's, its heartbeat's and its body's control and science
  connections; the reaper holds one and the wake listener one.
  `scripts/check-worker-compose.py` counts them.
- Memory: the worker has `mem_limit: 2g` in production and a `memswap_limit` equal to
  it, so it gets no swap. The four job kinds share that limit. A job that exceeds it
  kills the worker, which restarts. The reaper recovers the job once its lease or
  deadline lapses.
- Stop grace: `stop_grace_period: 75s`. This exceeds the 60 s lock limit for saving
  results plus the time to release the claim. A stop thus lets a running job release
  its claim as `worker_stopped`.

Settings (`.env.example`): `RESPONSE_JOB_POLL_SECONDS`, `RESPONSE_JOB_LEASE_SECONDS`,
`RESPONSE_HEARTBEAT_SECONDS`, `RESPONSE_SQL_DEADLINE_SECONDS`,
`RESPONSE_WALL_DEADLINE_SECONDS` and `RESPONSE_MAX_RETAINED_BYTES` set response jobs.
`ARTIFACT_JOB_POLL_SECONDS` (default 2) and `PREVIEW_JOB_POLL_SECONDS` (default 0.2) set
how long the other two loops wait after finding no job. `JOB_REAPER_INTERVAL_SECONDS`
(default 5) sets the seconds between reaper passes, for every kind. The compose files
pass `RESPONSE_JOB_POLL_SECONDS`, `RESPONSE_JOB_LEASE_SECONDS`,
`RESPONSE_HEARTBEAT_SECONDS` and `JOB_REAPER_INTERVAL_SECONDS` to the worker; the others
keep their defaults there.

The worker sets absolute deadlines when it claims the job and never renews them.
The lease only detects a lost worker. `core/attempt_policies.py` gives artifact
materializations the response job's default lease, heartbeat and deadlines. It gives
previews a 5 s lease, a 0.5 s heartbeat and a 10 s wall deadline.

The lease must be longer than the 60 s lock limit for saving results plus one
`RESPONSE_HEARTBEAT_SECONDS` interval. The transaction that saves results holds the job
row for up to 60 s. The heartbeat cannot renew the lease until that transaction commits.
The worker refuses to start otherwise and names both values. The defaults (120 s lease,
20 s heartbeat) pass.

## Recovery

A running response job holds one of its workspace's two execution slots. It keeps the
slot while it has a registered science backend. A watch thread beside each running job
body renews the lease.

The heartbeat refuses on a cancellation or an expired lease or deadline. It reads the
time from the database. The watch thread sets the body's stop event at that refusal or
when the worker starts to stop. The body's guard then refuses at its next checkpoint.

A preview is short enough to finish while the worker stops. When the body returns, the
loop terminates any registered backend and releases the claim. If the loop cannot
confirm that the backend is gone, the job keeps its slot. A job that would retry stays
`running` until the reaper takes it after its lease or deadline expires. A failed or
canceled job keeps its backend registered. The reaper tries to end that backend on
each pass until it is gone.

`make stuck-states` lists the job as `past_deadline` once its lease or deadline ended
one reaper pass ago ([Stuck states](stuck-states.md)). While the job has a registered
science backend, the guard refuses at its next checkpoint after the SQL deadline.
The reaper matches the backend by PID, start time and application name
(`fermplot-response:<lease token>`). It cancels and then terminates that backend.

A body still running at its wall deadline plus 5 s ends the worker with exit code 70.
Docker restarts the worker. The reaper recovers the job once its lease or deadline lapses.
The same recovery applies when the worker dies for any other reason. Once a response
job's lease ends, the reaper requeues it as `lease_expired`. The reaper fails a preview
as `lease_expired` because a preview has one attempt.

The reaper leaves alone a job that one of its own loops is running.

A `Missed a heartbeat` warning means the heartbeat met a database error. Most often,
the transaction that saves results holds the job row past the 2 s lock timeout.
The job keeps running and the next heartbeat renews the lease.

When both the lease and the wall deadline have expired, the first to expire determines
the failure code. The worker uses the database clock. A tie gives `deadline_exceeded`.

A failed job's `failure_code` is a `ResponseFailureCode` (`core/response_job_status.py`).
The table lists the codes the worker records. The worker requeues jobs for the codes
that allow retries, up to three attempts. The last attempt's code is the failure code.
Every other code fails the job at once and needs a new explicit recompute command after
the operator fixes the cause. A job with a cancellation request ends `cancelled`,
whatever code its claim ended with.

| Code | Retry | Meaning |
| --- | --- | --- |
| `authority_revoked` | | The initiating principal no longer holds live scientist authority in the workspace. |
| `busy_contention` | yes | A lock or statement wait ran past its bound, or publication ran past its 60 s budget. |
| `cancelled` | | The job was cancelled before it published. |
| `catalogue_changed` | | The catalogue epoch changed while the job read its inputs. A retry would read the new epoch, which no longer matches the job's admission pin. |
| `deadline_exceeded` | | The wall deadline ran out, before the lease or at the same instant. |
| `dependencies_changed` | | The run revision, catalogue epoch or resolver no longer match the job's admission pins. |
| `fence_missing` | | Publication began without the publication fence holding the job and its subject. |
| `implementation_changed` | | The evaluator or resolver implementation differs from the one pinned at admission. |
| `internal_error` | | The job body failed unexpectedly, or a refusal inside it named an undeclared code. |
| `lease_expired` | yes | The lease ran out before the wall deadline. |
| `lease_lost` | | The claim no longer held the job's lease token when its backend was recorded or its heartbeat ran. |
| `plan_changed` | | The active pilot plan is not the plan the job pinned. |
| `publication_fence_failed` | | At the final fence the claim had lost or run out of its lease, so nothing was published. |
| `response_retired` | | The response definition was retired. |
| `spec_version_stale` | | A newer spec version of the response exists. |
| `sql_deadline_exceeded` | | The SQL deadline ran out while a scientific backend was registered: a checkpoint saw it, or the reaper cancelled that backend's statement or terminated the backend. |
| `storage_refused` | | Retained storage refused the reservation; `failure_detail` names the refusal and its figures. |
| `worker_stopped` | yes | The worker was stopped while the job ran, without a cancellation. |

An artifact materialization request retries `lease_expired`, `worker_stopped` and
`busy_contention`, within the same three attempts. It fails at once with
`sql_deadline_exceeded` when the reaper ends its snapshot past the SQL deadline. A request
with a cancellation ends `cancelled` whatever code its claim ended with. Its other codes
are in `docs/contracts/scientific-response-jobs.md` and `docs/contracts/artifacts.md`.
