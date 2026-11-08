# Response runtime

`python -m app.workers.response_runtime` is the `response-runtime` compose service. The
main process runs the watchdog and keeps one supervisor subprocess alive; the supervisor
claims response jobs one at a time and runs each attempt in a contained child. It refuses
to start on any host without Linux pidfd support, so it runs only in the Linux backend
image. It never starts on macOS.

## What it needs

- The same `DATABASE_URL` as the API and ingestion worker, and a shared `/app/storage`
  parent containing `UPLOAD_STORAGE_DIR` and its sibling retained-file exclusion lock.
  Retained capacity is keyed on the measured upload device identity; a service that sees
  a different device cannot be admitted. Operator containers must share this parent too.
- `FEATURE_RESPONSES_ENABLED=true` and workspace enforcement, otherwise every claimed
  attempt fails closed with `capability_disabled`.
- An active registered pilot plan (`docs/ops/pilot-catalogue.md`), otherwise recompute
  admission refuses with `pilot_plan_inactive`.
- The `response-pid-holder` service, whose PID namespace the runtime joins
  (`pid: service:response-pid-holder`). Never recreate it while attempts run; see
  [Stranded attempts](#stranded-attempts).
- Connection budget: four unpooled connections (watchdog, supervisor, and the child's
  control plus science connection). `scripts/check-worker-compose.py` counts them.
- Preview handshake: a preview child has `RESPONSE_PREVIEW_HANDSHAKE_SECONDS` (default 5)
  to report its kernel identity, which a cold container start needs because it imports the
  application first. The wait is clamped to what remains of the request's original ten
  seconds, so a slow start eats the caller's budget and never extends it. A child that
  does not report in time is refused and never receives GO.
- Memory budget: each contained child caps its own address space with `RLIMIT_AS` before
  it reports its identity, so the cap covers scripted work as well as production work.
  The cap is the child's `VmSize` once its imports have loaded, read from
  `/proc/self/status` immediately before `setrlimit`, plus a work budget. The imports
  alone map more than the job budget, and they grow with the code, so a fixed cap would
  leave the work only whatever the imports had not yet used. The work budget is what
  the work itself may map: memory, thread stacks, and shared libraries it loads later.
  A job child's budget is 512 MiB, the coordinator memory of the background scalar row,
  which is ample for evidence that streams through a 4 MiB chunk buffer; a preview child
  and an artifact child each get 1 GiB. A child that exceeds its cap fails closed: the
  allocation raises, the attempt ends with a closed failure code, and the slot is
  released once its exit is proven. Raise `RESPONSE_ADDRESS_SPACE_BYTES`,
  `RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES` or `ARTIFACT_ADDRESS_SPACE_BYTES` (each a work
  budget in bytes) only with evidence of what needed the memory; a child wanting more is
  usually accumulating something it should be streaming. Without `/proc` (macOS
  development) the budget alone is the cap.

Settings (`.env.example`): `RESPONSE_SUPERVISOR_POLL_SECONDS`,
`RESPONSE_ATTEMPT_LEASE_SECONDS`, `RESPONSE_HEARTBEAT_SECONDS`,
`RESPONSE_WATCHDOG_INTERVAL_SECONDS`, `RESPONSE_SQL_DEADLINE_SECONDS`,
`RESPONSE_WALL_DEADLINE_SECONDS`, `RESPONSE_MAX_RETAINED_BYTES`,
`RESPONSE_ADDRESS_SPACE_BYTES`, `RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES`,
`RESPONSE_PREVIEW_POLL_SECONDS`, `RESPONSE_PREVIEW_HANDSHAKE_SECONDS`.
The deadlines are absolute
from the claim and are never renewed; the lease only detects a lost supervisor.

The lease must be longer than the 60 s publication lock bound plus one
`RESPONSE_HEARTBEAT_SECONDS`: a publication holds the attempt row for up to 60 s, and the
heartbeat cannot renew the lease until it commits. The runtime refuses to start otherwise
and names both values. The defaults (120 s lease, 20 s heartbeat) pass.

## Recovery

An attempt occupies one of a workspace's two execution slots until it is released. A
successful publication finishes the attempt but does not release it: the supervisor
releases it after waiting for the child's real exit, and the watchdog does the same for an
attempt whose supervisor disappeared. Release requires proof that the child exited: a pidfd
opened on the recorded PID with matching start ticks, terminated with SIGTERM then SIGKILL,
or a PID that no longer exists or now belongs to a different process. It also requires
confirmed absence of the registered backend; successful signal delivery alone is
insufficient. If either proof fails, the exact backend identity and slot remain for recovery.
A retryable failure whose proof failed keeps its job `running`; the watchdog retries the
proof every pass, and `make stuck-states` lists the attempt as `past_deadline` once its
lease or deadline ended one pass ago ([Stuck states](stuck-states.md)).
The original SQL
deadline is enforced while a science backend is registered: the guard refuses at its next
checkpoint, and both the supervisor and the watchdog cancel and then terminate the backend
matched by PID, start time and application name (`fermplot-response:<attempt id>`).

An attempt claimed on another host or PID namespace is never touched by a local watchdog.
The runtime therefore runs in the PID namespace of `response-pid-holder`, a `pause`
container pinned by digest whose PID 1 owns the namespace and reaps the processes it
inherits. Recreating `response-runtime` (a deploy, `up -d --force-recreate`, a crash and
restart) keeps that namespace. When the old runtime's main process exits, Docker kills
every other process of its container, and the new runtime's watchdog finds each recorded
supervisor and child gone or verifies their exit by pidfd, then releases the attempt as
`supervisor_lost`. A response job requeues once its lease has expired; a preview is
released at its deadline. A supervisor that is a zombie counts as exited.

A `Missed a heartbeat` warning means a publication held the attempt row past the 2 s
lock timeout; the supervisor keeps running and the next beat renews the lease. Any other
supervisor error ends the supervisor after it finalises the attempt as `supervisor_lost`,
and the runtime restarts it.

When both the lease and the wall deadline have run out, the one that ran out first names
the failure, read against the database clock; a tie is `deadline_exceeded`. An attempt
whose lease lapsed and whose supervisor is gone is recorded as `supervisor_lost`.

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
| `worker_stopped` | yes | The child or its consumer was signalled to stop without a cancellation. |

An artifact materialization request retries `supervisor_lost`, `lease_expired`,
`worker_stopped` (the child or its consumer was signalled to stop without a cancellation) and
`busy_contention`, within the same three attempts. A request with a cancellation ends
`cancelled` whatever code its attempt reports.

## Stranded attempts

Two cases still leave attempts unreleased, because their exit cannot be proven from
inside a container:

- The holder was recreated or restarted (`docker compose down`, a Docker daemon restart
  without live-restore, an edit to its service), so the runtime now runs in a new
  namespace.
- The host rebooted, so the boot id differs. On one host this does mean the old processes
  are gone, but a different boot id cannot be told apart from a different host.

List them from inside the running runtime, so the report compares against its identity:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec response-runtime python -m app.db.stuck_states
```

`make stuck-states STUCK_ARGS='--boot-id UUID --pid-namespace-inode N'` runs the same
report from an operator checkout ([Stuck states](stuck-states.md)). They
are its `contained_attempt` rows. Each listed attempt still holds its workspace slot, and an artifact or preview
attempt its preparation admission. Do not edit the rows by hand.

For each other PID namespace on the live boot, and for each other boot, the report's
`release_commands` names the host command that releases its attempts. Run it on the
Docker host, from an operator checkout with `DATABASE_URL` set, as root:

```sh
sudo env "PATH=$PATH" "DATABASE_URL=$DATABASE_URL" \
  make release-stranded-attempts RELEASE_ARGS='--pid-namespace-inode N'
sudo env "PATH=$PATH" "DATABASE_URL=$DATABASE_URL" \
  make release-stranded-attempts RELEASE_ARGS='--host-boot-id UUID'
```

`python -m app.workers.stranded_release` takes exactly one of the two options. It refuses
unless it runs as root in the host's own PID namespace, since only there does `/proc` show
every process and the journal list this host's boots.

- `--pid-namespace-inode N` reads every process's `/proc/<pid>/ns/pid` and
  `/proc/<pid>/mountinfo`, and refuses, naming the inode and each reference, while a
  process lives in the namespace, an `nsfs` mount bind-mounts `pid:[N]`, or a process
  cannot be read. With no reference left it releases the attempts recorded under that
  inode on the current boot.
- `--host-boot-id UUID` reads `journalctl --list-boots` (JSON where this systemd supports
  it, plain text otherwise) and refuses, naming the boot id and the reason, when the id is
  the current boot, the journal cannot be read, the journal keeps no earlier boots
  (volatile journal storage), or the journal does not list the id. An id the journal does
  not know may be another host's, so it is never released. Otherwise it releases every
  attempt recorded under that boot.

Released attempts are unreleased response, preview and artifact attempts, finalised as
`supervisor_lost` through the watchdog's finalisers after any registered backend is
terminated. The command prints one line per released attempt. An attempt whose backend it
could not confirm absent stays occupied and is printed as `retained_backend_unconfirmed`,
and the command exits 1; run it again. A second run with nothing left releases nothing.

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
without one, such as macOS, it skips. `make ci-export-containment` also runs it, under
the export seccomp profile, and there a missing capability fails instead of skipping.

The minimum R2 preview runs API, ingestion worker, response runtime and operator commands
in Linux containers sharing the `/app/storage` parent; macOS processes must not share a
configured capacity row with those services.
