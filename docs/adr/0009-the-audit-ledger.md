# ADR-0009: The audit ledger is append-only, hash-chained, and written by every command

Date: 2026-10-24. Status: decided; the chain exists (probes AU1 to AU6, 0 violations);
the id-under-lock change (readiness W-41) and the loader's rows (ADR-0007) are not yet
delivered.

## Context

`audit_logs` is partitioned by month, hash-chained by trigger (`audit_log_hash_chain`),
with a chain head table, an idempotency-key table and closed vocabularies for action and
target type. Alpha held 3,580 rows after five weeks. Two gaps: audit ids are not
contiguous (probe AU7: 12 gaps), and a gap from a rolled-back insert cannot be told from a
deletion, so "verify" cannot prove append-only; and the writers outside the command spine
(the corpus loader, and until the slice the run writers) logged by hand or not at all.

## Decision

- Every command on either runner writes one audit row in the transaction that commits the
  change, with `before` and `after` for the fields it changed. A command that changes
  nothing writes no row and returns its receipt.
- The audit id is drawn under the chain-head lock (W-41), so an id that was drawn is either
  committed or rolled back with the chain head seeing it; AU7 then becomes a real detector.
- Workspace-owned targets carry `workspace_id` on the row; the one global capacity row is
  the only null, and probe W9 stays at 0.
- The ledger is evidence, not a lookup table: replay uses receipts (ADR-0001), reads use
  revisions, and nothing joins the ledger on the hot path.

## Rejected alternatives

- **Event sourcing with the ledger as the event store.** The ledger records metadata
  changes; the bulk data changes are generation replacements (ADR-0005) that no ledger
  should carry row by row.
- **Dropping the hash chain for a simpler append-only table.** The chain is what lets an
  operator prove no row was altered; its cost is one trigger per write.

## What would show it wrong

- Probe AU7 after W-41: a gap means a deletion.
- Probe AU2 in a non-UTC session: the hash recomputation must still match (the runbook says
  verify in UTC; the decision is that this holds in any session after the hash function
  normalises time).
- A run status transition count on alpha after the loader goes through the writers: must be
  540 or more.

## Reversibility

Low by design. An append-only ledger that can be reversed is not one.
