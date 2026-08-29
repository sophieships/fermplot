# Ingestion worker contract

Locked 2026-08-29. Amendments are append-only.

## Lease and claim

- A worker claims one eligible job with `FOR UPDATE SKIP LOCKED`, writes the
  lease owner and timestamps, increments the attempt, and commits that claim
  before scientific processing starts.
- A lease is active only while `status = 'running'` and `lease_expires_at` is
  in the future. The owner renews it through a separate database session so a
  heartbeat is visible while the scientific transaction remains uncommitted.
- One job has at most one active lease. A data source has at most one active
  ingestion or reprocess generation. Database constraints are the final
  enforcement for both invariants.
- `LISTEN/NOTIFY` is only a low-latency wake-up hint. Periodic polling is always
  enabled and is the correctness path when notifications are delayed or lost.
- The workspace identifier captured when the job is enqueued is immutable and
  must match the source, run, and every row written on every attempt.

## Retry and terminal states

- `available_at` gates claims. A transient infrastructure failure returns the
  job to `pending` with exponential backoff of `min(2^(attempt-1), 300)` seconds.
- Five attempts is the default ceiling. Exhaustion changes the job to
  `dead_letter`, records `failure_kind = 'exhausted'`, and clears the lease.
- Malformed files, invalid or incomplete worker payloads, missing workspace
  snapshots, and other deterministic input failures are permanent. They move
  directly to `dead_letter` with `failure_kind = 'permanent'` and are not
  automatically retried.
- An expired running lease is reclaimable. Reaping changes it back to `pending`
  (or to `dead_letter` if the ceiling is exhausted), records an expired-lease
  failure, applies the same backoff, and clears the old lease.
- Operator retry is explicit: it clears terminal failure details, resets the
  attempt counter, sets `available_at` to now, and resumes the same generation.
  The immutable workspace snapshot and source association are never replaced.

## Replay and visibility

- An ingestion job ID is the generation ID. Raw and normalized rows carry it;
  curated measurements, imported samples, and imported assay results carry it
  directly as well.
- A retry first removes only artifacts owned by its own incomplete generation.
  Deterministic generation-scoped uniqueness is enforced for raw, normalized,
  curated, sample, and assay-result identities, so replay after any step cannot
  duplicate rows.
- A reprocess generation never deletes or supersedes the prior canonical
  generation before the replacement transaction commits successfully. On
  success, the transaction removes the former canonical artifacts and marks
  prior jobs superseded; on failure or crash, the former generation remains the
  complete visible result.
- Heartbeats never commit scientific output. All raw, normalized, curated,
  completion, canonical replacement, and run-revision writes for one attempt
  commit atomically.
- Worker lifecycle audit events are append-only and use the deterministic key
  `<job-id>:<attempt>:<event>`. Database uniqueness makes replay idempotent;
  audit rows are never deleted to make a retry work. The hash-chain trigger
  remains the only writer of audit hashes.

## Crash boundary proof

Tests inject crashes after raw, normalized, curated, and audit writes. After
lease expiry and replay, each generation must have exactly one result at every
stage, the canonical generation must be complete, logical worker audit events
must appear once, and the audit hash chain must still verify.

## Asynchronous upload and polling amendment (2026-08-29)

- Creating an upload persists the bounded file, source, run, and ingestion job,
  commits that queue state, and returns `202 Accepted`. The response identifies
  those resources and reports the durable job status; it never presents queued
  work as completed or fabricates row, column, time-range, or resolution counts.
- A non-forced upload whose content already has a completed canonical result
  returns `200 OK` with that terminal result and `is_duplicate = true`. When the
  same source already has an active generation, upload returns `202 Accepted`
  for that existing job instead of creating a second generation. A forced
  duplicate returns `202 Accepted` for a new reprocess generation, or for the
  existing active generation when one is already present.
- `POST /ingestions/{source_id}/reprocess` returns `202 Accepted` for a newly
  queued generation. A direct reprocess request while that source already has
  an active generation fails with `409 ingestion_already_active` and identifies
  the active job, so API clients cannot mistake a prior request for a new one.
- Upload and reprocess HTTP handlers never execute scientific ingestion. Queue
  creation does not advance a run revision. The worker commits scientific
  output, the completed job, its terminal result, and the run revision in one
  transaction, preserving the revision visibility boundary.
- `GET /ingestions/{job_id}` is the durable progress and recovery resource. In
  addition to lifecycle timestamps and the current step, a completed response
  includes the run revision plus the row, column, time-range, resolution,
  skipped-measurement, and warning fields used by the upload success summary.
  A terminal failure exposes a safe user-facing cause and whether an authorized
  retry is currently allowed; internal exception text is not part of the public
  payload.
- An authorized technician may retry a retryable terminal failure. Retry resumes
  the same generation and immutable workspace snapshot, returns `202 Accepted`,
  and follows the operator-retry rules above. Completed and superseded jobs are
  not retryable.
- The upload client polls the workspace-scoped job resource with bounded
  exponential backoff, beginning at one second and capped at five seconds. It
  may refresh immediately after reconnect or refocus, aborts outstanding work on
  navigation, unmount, or workspace change, and stops permanently at a terminal
  state. Polling is the first delivery mechanism; this contract does not require
  SSE.
- Queued and running uploads remain on the upload page with truthful progress.
  Navigation to the run happens only after completion and remains a user action;
  refresh or navigation cannot lose or create a job because Recent uploads and
  the Data Library rediscover the same durable job resource.

This amendment is a breaking response transition for clients that treated a
successful upload or reprocess request as a synchronous `201 Created` result.
Such clients must accept `202`, retain the returned job identity, and poll until
a terminal state before consuming result counts or the new run revision.
