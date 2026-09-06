# Response runtime

`python -m app.workers.response_runtime` is the `response-runtime` compose service. The
main process runs the watchdog and keeps one supervisor subprocess alive; the supervisor
claims response jobs one at a time and runs each attempt in a contained child. It refuses
to start on any host without Linux pidfd support, so it runs only in the Linux backend
image. It never starts on macOS.

## What it needs

- The same `DATABASE_URL` as the API and ingestion worker, and the same
  `UPLOAD_STORAGE_DIR` mount. Retained capacity is keyed on the measured device identity
  of that mount; a service that sees a different device cannot be admitted.
- `FEATURE_RESPONSES_ENABLED=true` and workspace enforcement, otherwise every claimed
  attempt fails closed with `capability_disabled`.
- An active registered pilot plan (`docs/ops/pilot-catalogue.md`), otherwise recompute
  admission refuses with `pilot_plan_inactive`.
- Connection budget: four unpooled connections (watchdog, supervisor, and the child's
  control plus science connection). `scripts/check-worker-compose.py` counts them.

Settings (`.env.example`): `RESPONSE_SUPERVISOR_POLL_SECONDS`,
`RESPONSE_ATTEMPT_LEASE_SECONDS`, `RESPONSE_HEARTBEAT_SECONDS`,
`RESPONSE_WATCHDOG_INTERVAL_SECONDS`, `RESPONSE_SQL_DEADLINE_SECONDS`,
`RESPONSE_WALL_DEADLINE_SECONDS`, `RESPONSE_MAX_RETAINED_BYTES`. The deadlines are absolute
from the claim and are never renewed; the lease only detects a lost supervisor.

## Recovery

An attempt occupies one of a workspace's two execution slots until it is released. The
watchdog releases an attempt only after it has proven the child exited: a pidfd opened on
the recorded PID with matching start ticks, terminated with SIGTERM then SIGKILL, or a PID
that no longer exists or now belongs to a different process. If a registered scientific
backend is still present, it is cancelled and then terminated by PID, start time and
application name (`fermplot-response:<attempt id>`).

An attempt claimed on another host or PID namespace is never touched by a local watchdog.
Reclaiming that slot requires verified termination of the service or container that
claimed it; there is no cross-host recovery. Read `response_job_attempts` for the recorded
host boot id and namespace before acting.

Failure codes that retry automatically (at most three attempts): `supervisor_lost`,
`lease_expired`, `busy_contention`, `catalogue_changed`. Every other code is terminal and
needs a new explicit recompute command after the cause is fixed: `authority_revoked`,
`capability_disabled`, `plan_changed`, `implementation_changed`, `spec_version_stale`,
`response_retired`, `evaluation_unavailable`, `storage_refused`, `deadline_exceeded`,
`internal_error`.

## Verifying containment

`make ci-response-containment` builds the dev backend image, starts the compose database and
runs `tests/test_response_containment.py` inside the container against
`fermplot_test_containment`. It proves parent loss before and after extraction, cancellation
during pure computation, the child's own wall timer with parent and watchdog gone, refusal
to signal a recycled PID, foreign-host attempts left alone, backend cancellation of a long
SQL statement and same-volume admission with a mismatched-device refusal. Run it before a
release and after any change under `app/workers/response_*` or `process_identity.py`.

The minimum R2 preview runs API, ingestion worker, response runtime and operator commands
in Linux containers sharing `fermplot_uploads`; macOS processes must not share a configured
capacity row with those services.
