# ADR-0001: The revision identifies a read, the receipt identifies a write

Date: 2026-10-24. Status: decided; proved on the run slice (`assess/31-run-slice`).

## Context

fermPlot keeps three freshness signals that answer the same question, "is what I am
looking at the current state": `runs.data_revision` for scientific data, `record_revision`
and `context_revision` for authored objects, and the ETag a detail read returns. On the
write side it keeps two: a `CommandReceipt` row for the 36 operations that run through the
workspace command runner, and nothing but an audit row for the other 48 write routes. On
alpha (2026-10-23) the second group had written 2,200 audit rows and no receipt, and no
retried request could be told from a new one.

The frontend reflected the same split. `useRunData` keyed its cache on the run's
`data_revision` and never showed a stale series. `useRunDetail` kept its own ETag memory in
component state outside the query cache, and the event, phase and count queries carried no
revision at all, so one run was cached in two places that could disagree.

## Decision

A read is identified by the revision of what it reads, and a write is identified by the
receipt it produces.

- Every cache key for data that a revision governs carries that revision. For a run, every
  query under `runKeys` (`frontend/src/features/runs/lib/query-keys.ts`) that reads run
  data, events, samples, assays, curation or analysis takes `data_revision` as a key
  segment; the run record itself is keyed by run id and refreshed by conditional GET on its
  ETag, which the backend derives from `data_revision` and `updated_at`. Installing a newer
  revision removes every entry keyed by an older one.
- Every workspace write produces exactly one `CommandReceipt` naming the operation, the
  idempotency key, the result kind and id, and the revision the write left behind. A client
  that cannot confirm an outcome retries with the same key and receives the same receipt,
  marked `Command-Replayed: true`. The receipt, not the response body, is what the client
  caches and reconciles against.
- A refusal commits nothing and produces no receipt (`chk_command_receipts_status_code`
  admits 2xx only). The failure record a contract requires (readiness H-1, `DurableRefusal`)
  is a separate row the handler stages before raising.

## Rejected alternatives

- **Timestamps as freshness.** `updated_at` moves on writes that do not change what a reader
  sees (1,110 of 1,116 run audit updates on alpha were response-job scalar publications).
  A counter that moves only when scientific identity changes is what the run-data contract
  already defines; the decision is to use it everywhere, not to add a fourth signal.
- **ETag only, no revision in keys.** An ETag tells one request whether its copy is current.
  It cannot tell a cache which of its other entries are now wrong. The revision in the key
  does that structurally, with no invalidation list to maintain.
- **Audit row as write identity.** Audit rows are append-only evidence, not a lookup table
  for replay; they carry no request hash and no result pointer. The receipt table has the
  unique key `(workspace, principal, operation, idempotency_key)` that replay needs (probe R9).

## What would show it wrong

- A reader that needs data at a revision the key cannot name: a response job that pins a
  manifest at `run_revision` N while the chart shows N+1 is correct behaviour under this
  rule, so the probe is the opposite case, a cache hit at revision N for a request that asked
  for N+1 (the `use-run-detail-revisions` tests cover the late-read case).
- A write whose receipt names a revision the read side never observes. Probe: for each
  receipt with `result.data_revision`, the run's `data_revision` is greater or equal; alpha
  probe R11 (receipt revision vs experiment revision) is the existing form.
- The cold-agent benchmark on the slice question: the correct answer in the new tree is a
  five-layer chain (hook, replay store, route, runner, receipt row) and cost 29 turns
  against 14 for "nothing prevents it" in the old tree. If a second slice does not bring
  that down with one documented entry point, the layering is too deep.

## Reversibility

High. Revisions in keys are a frontend convention enforced by a lint rule; removing a
segment is a one-line change per key. Receipts are rows in one table with no consumer other
than replay and the receipt reads; dropping them loses replay safety and nothing else.
