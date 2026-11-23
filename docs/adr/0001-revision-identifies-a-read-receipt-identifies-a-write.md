# ADR-0001: The data revision identifies a read, and the receipt identifies a write

## Problem

A client had three signs that its copy was current: the data revision of a run, the
revision counters of a study and the ETag of a detail read. The browser kept the run
record and the run data in two caches that could disagree.

The commands on the workspace runner stored a receipt for each write. Forty-eight other
write routes stored only an audit entry: 2,200 entries on alpha, and no receipt. The
server could not tell a retried request from a new request.
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite".)

## Decision

- The data revision of a run identifies each read of its data. Each cache key for run
  data in the browser holds the data revision.
- When a newer data revision arrives, the browser removes the cached run data of older
  revisions.
- The browser keys the run record by the run id. It reads the record again with the ETag
  of its copy, and the server answers "not modified" when nothing changed.
- The receipt identifies a write. Each accepted workspace command leaves exactly one
  receipt. It names the operation, the idempotency key, the result and, where one
  applies, the revision that the command left.
- A client that cannot confirm an outcome sends the command again with the same
  idempotency key. The server checks the access of the principal again, then returns the
  stored receipt.
- A refused command changes nothing and leaves no receipt.

Rule: `docs/contracts/run-data.md`, "Revision-addressed cache", and
`docs/agents/write-path.md`, "What each layer guarantees".

## Rejected options

- **Use the time of the last change.** It changes on writes that change nothing a reader
  sees. On alpha, 1,110 of 1,116 run updates in the audit trail were response job results
  that changed no observation (same evidence file).
- **Use the ETag alone.** An ETag tells one request that its copy is current. It cannot
  tell the cache which other entries are old.
- **Use the audit entry as the identity of a write.** It holds no hash of the request and
  no reference to the result, so it cannot answer a retry.

## What would show it wrong

- The browser shows run data of revision N after it received revision N+1.
- A receipt names a data revision that is greater than the current data revision of its
  run.
- Two attempts of one command with the same idempotency key both change the data.

## Cost to reverse

Medium. One key factory for each resource builds the cache keys that hold the data
revision. Receipts are harder to remove: jobs, audit entries and study records refer to
them.
