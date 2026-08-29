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
