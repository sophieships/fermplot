# ADR-0009: The audit ledger is append-only, hash-chained, and written by every command

Date: 2026-10-24. Status: decided; the chain exists. Drawing the audit id under the
chain-head lock and the loader's rows (ADR-0007) are not yet delivered.

## Context

`audit_logs` is partitioned by month. It is **hash-chained** by a trigger
(`audit_log_hash_chain`): each row stores a hash of its own fields and the hash of the row
before it, and a chain-head table names the newest row. An idempotency-key table and closed
vocabularies for action and target type sit beside it. Alpha held 3,580 rows after five
weeks, and the chain invariants AU1 to AU6 in
`docs/evidence/2026-10-24-architecture-assessment.md` had 0 violations.

Two gaps. First, audit ids were not contiguous (invariant AU7: 12 gaps), and a gap left by
a rolled-back insert cannot be told from a deletion, so a verifier could not prove the
ledger append-only. Second, the writers outside the command runner, the corpus loader and
until the slice the run writers, logged by hand or not at all.

## Decision

- Every command on either runner writes one audit row in the transaction that commits the
  change, with `before` and `after` for the fields it changed. A command that changes
  nothing writes no row and returns its receipt.
- The audit id is drawn under the chain-head lock. An id that was drawn is then either
  committed or rolled back with the chain head seeing it, and a gap means a deletion.
- Workspace-owned targets carry `workspace_id` on the row. The one global retained-storage
  capacity row is the only null, and invariant W9 stays at 0.
- The ledger is evidence, not a lookup table. Replay uses receipts (ADR-0001), reads use
  revisions, and nothing joins the ledger on the hot path.

## Rejected alternatives

- **Event sourcing with the ledger as the event store.** The ledger records metadata
  changes. The bulk data changes are generation replacements (ADR-0005) that no ledger
  should carry row by row.
- **Dropping the hash chain for a simpler append-only table.** The chain is what lets an
  operator prove no row was altered. Its cost is one trigger per write.

## What would show it wrong

- Invariant AU7 after the id-under-lock change: a gap means a deletion.
- Invariant AU2 in a session whose time zone is not UTC: recomputing a row's hash must give
  its stored hash. The runbook says to verify in UTC; the decision is that this holds in
  any session once the hash function normalizes time.
- The run status transition count on alpha after the loader goes through the writers: it
  must be 540 or more.

## Reversibility

Low by design. An append-only ledger that can be reversed is not one.
