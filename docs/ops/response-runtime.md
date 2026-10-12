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
- Connection budget: four unpooled connections (watchdog, supervisor, and the child's
  control plus science connection). `scripts/check-worker-compose.py` counts them.
- Preview handshake: a preview child has `RESPONSE_PREVIEW_HANDSHAKE_SECONDS` (default 5)
  to report its kernel identity, which a cold container start needs because it imports the
  application first. The wait is clamped to what remains of the request's original ten
  seconds, so a slow start eats the caller's budget and never extends it. A child that
  does not report in time is refused and never receives GO.
- Memory budget: each contained child caps its own address space with `RLIMIT_AS` before
  it reports its identity, so the cap covers scripted work as well as production work.
  A job child defaults to 512 MiB, the coordinator memory of the background scalar row,
  which is ample for evidence that streams through a 4 MiB chunk buffer; a preview child
  defaults to 1 GiB. A child that exceeds its cap fails closed: the allocation raises,
  the attempt ends with a closed failure code, and the slot is released once its exit is
  proven. Raise `RESPONSE_ADDRESS_SPACE_BYTES` or `RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES`
  only with evidence of what needed the memory; a child wanting more is usually
  accumulating something it should be streaming.

Settings (`.env.example`): `RESPONSE_SUPERVISOR_POLL_SECONDS`,
`RESPONSE_ATTEMPT_LEASE_SECONDS`, `RESPONSE_HEARTBEAT_SECONDS`,
`RESPONSE_WATCHDOG_INTERVAL_SECONDS`, `RESPONSE_SQL_DEADLINE_SECONDS`,
`RESPONSE_WALL_DEADLINE_SECONDS`, `RESPONSE_MAX_RETAINED_BYTES`,
`RESPONSE_ADDRESS_SPACE_BYTES`, `RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES`,
`RESPONSE_PREVIEW_POLL_SECONDS`, `RESPONSE_PREVIEW_HANDSHAKE_SECONDS`.
The deadlines are absolute
from the claim and are never renewed; the lease only detects a lost supervisor.

## Recovery

An attempt occupies one of a workspace's two execution slots until it is released. A
successful publication finishes the attempt but does not release it: the supervisor
releases it after waiting for the child's real exit, and the watchdog does the same for an
attempt whose supervisor disappeared. Release requires proof that the child exited: a pidfd
opened on the recorded PID with matching start ticks, terminated with SIGTERM then SIGKILL,
or a PID that no longer exists or now belongs to a different process. It also requires
confirmed absence of the registered backend; successful signal delivery alone is
insufficient. If either proof fails, the exact backend identity and slot remain for recovery.
The original SQL
deadline is enforced while a science backend is registered: the guard refuses at its next
checkpoint, and both the supervisor and the watchdog cancel and then terminate the backend
matched by PID, start time and application name (`fermplot-response:<attempt id>`).

An attempt claimed on another host or PID namespace is never touched by a local watchdog.
Reclaiming that slot requires verified termination of the service or container that
claimed it; there is no cross-host recovery. Read `response_job_attempts` for the recorded
host boot id and namespace before acting.

Failure codes that retry automatically (at most three attempts): `supervisor_lost`,
`lease_expired`, `busy_contention`, `catalogue_changed`. Every other code is terminal and
needs a new explicit recompute command after the cause is fixed: `authority_revoked`,
`capability_disabled`, `plan_changed`, `implementation_changed`, `spec_version_stale`,
`response_retired`, `storage_refused`, `deadline_exceeded`, `sql_deadline_exceeded`,
`internal_error`.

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
to signal a recycled PID, foreign-host attempts left alone, backend cancellation of a
long SQL statement and same-volume admission with a mismatched-device refusal.

The minimum R2 preview runs API, ingestion worker, response runtime and operator commands
in Linux containers sharing the `/app/storage` parent; macOS processes must not share a
configured capacity row with those services.
