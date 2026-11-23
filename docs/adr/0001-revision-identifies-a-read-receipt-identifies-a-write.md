# ADR-0001: The revision identifies a read, the receipt identifies a write

Date: 2026-10-24, revised 2026-11-22 (#1994). Status: decided; first applied to the run
writers in PR #1485. In that PR the run data and event keys carry the revision; the other
run keys do not yet (#1486).

## Context

A **freshness signal** is anything a reader uses to ask "is my copy current". On this date
fermPlot kept three: `runs.data_revision`, a counter that moves when a run's observations
change; `record_revision` and `context_revision`, counters on authored objects such as
studies; and the ETag a detail read returns, a header that names one response. They
answered the same question in three ways.

On the write side the code kept two records of a write. The 36 operations on the workspace
command runner stored a **receipt**, a row that names the write and its result. The other
48 write routes stored only an **audit row**, a record of what changed. On alpha the second
group had written 2,200 audit rows and no receipt, so a retried request could not be told
from a new one.

The browser showed the same split. The run data hook keyed its cache on `data_revision`
and never showed a stale series. The run detail hook kept its own ETag outside the query
cache. The event, phase and count queries carried no revision at all, so one run was
cached in two places that could disagree.

## Decision

A read is identified by the revision of what it reads. A write is identified by the
receipt it produces.

- Every cache key for data that a revision governs carries that revision as a key segment.
  For a run, every query under `runKeys` (`frontend/src/features/runs/lib/query-keys.ts`)
  that reads run data, events, samples, assays, curation or analysis takes
  `data_revision`. The run record itself is keyed by run id and refreshed by a conditional
  GET on its ETag, which the backend derives from `data_revision` and `updated_at`.
  Installing a newer revision removes every entry keyed by an older one.
- Every workspace write produces exactly one receipt. The receipt names the operation, the
  idempotency key, the kind and id of what was written, and the revision the write left
  behind. The key is the one the client sent or, for a command whose key is optional and
  that arrived without one, a key the runner minted (`docs/contracts/conventions.md`,
  "Idempotency keys"). A client that cannot confirm an outcome
  retries with the same key and receives the same receipt, marked `Command-Replayed: true`.
  The receipt, not the response body, is what the client caches and reconciles against.
- A refusal commits nothing and produces no receipt. The receipt table's CHECK admits
  status codes in the 2xx range only. A failure record that a contract requires is a
  separate row, not a receipt, written outside the command transaction; no such record
  exists yet.

## Rejected alternatives

- **Timestamps as the freshness signal.** `updated_at` moves on writes that change nothing a
  reader sees. On alpha 1,110 of 1,116 run audit updates were response-job publications
  that changed no observation. The run-data contract already defines a counter that moves
  only when scientific identity changes; this decision uses it everywhere instead of adding
  a fourth signal.
- **ETag only, no revision in cache keys.** An ETag tells one request whether its copy is
  current. It cannot tell a cache which of its other entries are now wrong. A revision in
  the key does that by structure, with no invalidation list to maintain.
- **The audit row as the write identity.** Audit rows are append-only evidence. They carry
  no request hash and no result pointer, so they cannot answer a replay. The receipt table
  has the unique key on (workspace, principal, operation, idempotency key) that replay
  needs; see invariant R9 in `docs/evidence/2026-10-24-architecture-assessment.md`.

## What would show it wrong

- A cache hit at revision N for a request that asked for N+1. A response job that pins its
  inputs at revision N while the chart shows N+1 is correct under this rule. The
  `use-run-detail-revisions` tests cover a slow response for an older revision that arrives
  after a newer one.
- A receipt that names a revision the read side never reaches. The check: for each receipt
  with a `data_revision` in its result, the run's `data_revision` is greater or equal.
  Invariant R11 in the evidence file is the existing form of this check for studies.
- The cold-agent benchmark (`docs/evidence/2026-10-24-cold-agent-benchmark.md`). After
  PR #1485 the correct answer to "what stops a retried rename" is a five-step chain
  (browser hook, key store, route, runner, receipt row) and took 29 turns, against 14
  before it, when the answer was "nothing prevents it". If a second slice does not bring
  that down with one documented entry point, the layering is too deep.

## Reversibility

High. Revisions in keys are a frontend convention enforced by a lint rule; removing a
segment is a one-line change per key. Receipts are rows in one table with no consumer other
than replay and the receipt reads; dropping them loses replay safety and nothing else.
