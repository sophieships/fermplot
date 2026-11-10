# Response runtime

The `worker` compose service (`python -m app.workers`) runs scientific jobs beside
ingestion (`workers/job_threads.py`). Three loop threads, one each for response jobs,
artifact materializations and response previews, each claim one job at a time and call
its job body in the worker process. A fourth thread, the reaper, recovers attempts no
loop of this process is running. SIGTERM stops all of them with ingestion.

## What it needs

- The same `DATABASE_URL` as the API, and a shared `/app/storage` parent containing
  `UPLOAD_STORAGE_DIR` and its sibling retained-file exclusion lock. Retained capacity is
  keyed on the measured upload device identity; a service that sees a different device
  cannot be admitted. Operator containers must share this parent too.
- `FEATURE_RESPONSES_ENABLED=true` and workspace enforcement, otherwise every claimed
  attempt fails closed with `capability_disabled`.
- An active registered pilot plan (`docs/ops/pilot-catalogue.md`), otherwise recompute
  admission refuses with `pilot_plan_inactive`.
- Connection budget: thirteen unpooled connections beside the worker's pool. Each job
  thread holds its loop's, its heartbeat's and its body's control and science
  connections; the reaper holds one. `scripts/check-worker-compose.py` counts them.
- Memory: the worker has `mem_limit: 2g` in production, with swap equal to it. Ingestion
  and the three jobs share that bound; a job that exceeds it kills the worker, which
  restarts, and the reaper recovers the attempt once its lease lapses.
- Stop grace: `stop_grace_period: 75s`, longer than the 60 s publication lock bound plus
  finalisation, so a stop lets a running job finalise as `worker_stopped`.

Settings (`.env.example`): `RESPONSE_SUPERVISOR_POLL_SECONDS`,
`RESPONSE_ATTEMPT_LEASE_SECONDS`, `RESPONSE_HEARTBEAT_SECONDS`,
`RESPONSE_WATCHDOG_INTERVAL_SECONDS`, `RESPONSE_SQL_DEADLINE_SECONDS`,
`RESPONSE_WALL_DEADLINE_SECONDS`, `RESPONSE_MAX_RETAINED_BYTES`,
`RESPONSE_PREVIEW_POLL_SECONDS`, `ARTIFACT_SUPERVISOR_POLL_SECONDS`.
The deadlines are absolute from the claim and are never renewed; the lease only detects
a lost worker.

The lease must be longer than the 60 s publication lock bound plus one
`RESPONSE_HEARTBEAT_SECONDS`: a publication holds the attempt row for up to 60 s, and the
heartbeat cannot renew the lease until it commits. The worker refuses to start otherwise
and names both values. The defaults (120 s lease, 20 s heartbeat) pass.

## Recovery

An attempt occupies one of a workspace's two execution slots until it is released.
Release requires that the job body has returned and that the registered science backend
is confirmed absent. A watch thread beside each running body renews the lease and sets
the body's stop event when the heartbeat is refused (cancellation, revoked authority, a
lapsed lease) or the worker is stopping; the body's guard then refuses at its next
checkpoint. When the body returns, the loop terminates any registered backend and
finalises the attempt with its exit confirmed. If the backend cannot be confirmed
absent, the slot stays occupied and the reaper retries every pass; `make stuck-states`
lists the attempt as `past_deadline` once its lease or deadline ended one pass ago
([Stuck states](stuck-states.md)). The original SQL deadline is enforced while a science
backend is registered: the guard refuses at its next checkpoint, and the reaper cancels
and then terminates the backend matched by PID, start time and application name
(`fermplot-response:<attempt id>`).

A body still running at its wall deadline plus 5 s ends the worker with exit code 70;
Docker restarts it, and the reaper finalises the attempt once its lease or deadline has
lapsed. A worker that dies for any other reason leaves its attempts to the same path: a
response job requeues as `lease_expired` once its lease ends, and a preview is released
at its deadline. The reaper leaves alone an attempt one of its own loops is running.

A `Missed a heartbeat` warning means a publication held the attempt row past the 2 s
lock timeout; the job keeps running and the next beat renews the lease.

When both the lease and the wall deadline have run out, the one that ran out first names
the failure, read against the database clock; a tie is `deadline_exceeded`.

A failed job's `failure_code` is one of the codes below (`ResponseFailureCode` in
`core/response_job_status.py`; a CHECK on `response_jobs` refuses any other). An attempt
that ends without publishing records the same code as its `terminal_reason`, and one that
publishes records `published`; a CHECK on `response_job_attempts` refuses any other.
The codes marked retry requeue the job, within three attempts; the last attempt's code
is the failure. Every other code fails the job at once and needs a new explicit
recompute command after the cause is fixed. A job with a cancellation request ends
`cancelled`, whatever code its attempt reports.

| Code | Retry | Meaning |
| --- | --- | --- |
| `authority_revoked` | | The initiating principal no longer holds live scientist authority in the workspace. |
| `busy_contention` | yes | A lock or statement wait ran past its bound, or publication ran past its 60 s budget. |
| `cancelled` | | The attempt was cancelled, or another owner finished it, before it published. |
| `capability_disabled` | | The `responses` capability was turned off. |
| `catalogue_changed` | yes | The catalogue epoch changed while the attempt read its inputs. |
| `child_identity_mismatch` | | The child's handshake named a PID or start time other than the process the supervisor started. |
| `child_start_failed` | | The child could not be started, or its handshake was missing, malformed or incomplete. |
| `deadline_exceeded` | | The wall deadline ran out, before the lease or at the same instant. |
| `dependencies_changed` | | The run revision, catalogue epoch or resolver no longer match the job's admission pins. |
| `fence_missing` | | Publication began without the publication fence holding the job and attempt. |
| `implementation_changed` | | The evaluator or resolver implementation differs from the one pinned at admission. |
| `internal_error` | | The child failed unexpectedly, or its report was unreadable, too large or named an undeclared code. |
| `lease_expired` | yes | The lease ran out before the wall deadline. |
| `lease_lost` | | The attempt no longer matched its token when the child or its backend was recorded. |
| `plan_changed` | | The active pilot plan is not the plan the job pinned. |
| `publication_fence_failed` | | At the final fence the attempt was no longer live, so nothing was published. |
| `response_retired` | | The response definition was retired. |
| `spec_version_stale` | | A newer spec version of the response exists. |
| `sql_deadline_exceeded` | | The SQL deadline ran out while a scientific backend was registered. |
| `storage_refused` | | Retained storage refused the reservation; `failure_detail` names the refusal and its figures. |
| `supervisor_lost` | yes | The claiming supervisor died, or host evidence proved its processes gone. |
| `worker_stopped` | yes | The worker was stopped while the job ran, without a cancellation. |

An artifact materialization request retries `supervisor_lost`, `lease_expired`,
`worker_stopped` (the worker was stopped while the job ran, without a cancellation) and
`busy_contention`, within the same three attempts. A request with a cancellation ends
`cancelled` whatever code its attempt reports.

## Stranded attempts

The reaper acts on attempts from any host or PID namespace, so only an attempt whose
backend cannot be confirmed absent stays unreleased. `make stuck-states` lists them
([Stuck states](stuck-states.md)); run it inside the worker so the report compares
against the worker's identity:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec worker python -m app.db.stuck_states
```

Each listed attempt still holds its workspace slot, and an artifact or preview attempt
its preparation admission. Do not edit the rows by hand.

## Verifying containment

`make ci-response-containment` is part of `make ci` and of every main run; pull requests
do not run it. It builds a task-owned Linux image from `docker/backend/Dockerfile`. Each
invocation uses a fresh UUID for its image, container, upload volume and
`_containment_<uuid>` database. Both explicit test URLs pass the disposable database
guard, retain their separate credentials and query parameters, and change only the
database name and loopback host (to `host.docker.internal`). The launcher refuses an
existing database and removes only its resources after stopping the runner. It never
starts or reuses a Compose project. Before pytest, the app user proves pidfd and `pgrep`
availability, writable uploads, and distinct named-volume/tmpfs devices. Native
integration excludes containment; the dedicated lane requires Linux. It proves parent
loss before and after extraction, cancellation during pure computation and SQL with a
surviving supervisor, the child's own wall timer with parent and watchdog gone, refusal
to signal a recycled PID, foreign-host attempts left alone, release of a killed
runtime's attempt by a new runtime in the same namespace, a second runtime leaving a live
runtime's attempt alone, a zombie supervisor counting as exited, backend cancellation of a
long SQL statement and same-volume admission with a mismatched-device refusal.

`tests/test_pid_namespace_release_linux.py` starts a process in a new PID namespace,
records an attempt under that namespace's inode and shows the release refusing while the
process lives and releasing the attempt after it exits, beside an unreaped process of its
own. It needs an unprivileged user namespace. The integration lane, including a pull
request's, runs it natively on the self-hosted runner, which allows one; on a host
without one, such as macOS, it skips.

The minimum R2 preview runs the API, the worker and operator commands in Linux
containers sharing the `/app/storage` parent; macOS processes must not share a
configured capacity row with those services.
