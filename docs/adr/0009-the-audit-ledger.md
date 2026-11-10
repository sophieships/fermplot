# ADR-0009: The audit ledger is append-only by privilege and written by every command

Date: 2026-10-24, revised 2026-11-09 (#1988, #1981). Status: decided; append-only by
privilege is delivered. The loader writes its runs' status rows (ADR-0007).

## Context

`audit_logs` is partitioned by month. An idempotency-key table and closed vocabularies for
action and target type sit beside it. Alpha held 3,580 rows after five weeks.

Until 2026-11-09 a trigger hash-chained the rows, and every audit insert held one
chain-head row until its transaction ended, so every audited write queued behind every
other. Four concurrent ingestions of 10,000 source rows each measured a longest audit
insert of 47.191 s, with audit inserts taking 60% of attempt time
(`docs/performance/audit-contention.md`). Nothing read the chain, and with no anchor
outside the database anyone who could write the database could recompute every hash.

The writers outside the command runner, the corpus loader and until the slice the run
writers, logged by hand or not at all.

## Decision

- Every command on the workspace runner or the platform runner (ADR-0003) writes one audit
  row in the transaction that commits the change, with `before` and `after` for the fields
  it changed. A command that changes nothing writes no row and returns its receipt.
- The ledger is append-only by privilege. The application role holds `SELECT` and `INSERT`
  on the audit tables and no `UPDATE` or `DELETE` (`_revoke_audit_mutation_privileges` in
  `backend/app/db/app_role.py`, re-applied on every role repair). An audit insert takes no
  lock shared with other writers.
- Workspace-owned targets carry `workspace_id` on the row. The one global retained-storage
  capacity row is the only null, and invariant W9 stays at 0.
- The ledger is evidence, not a lookup table. Replay uses receipts (ADR-0001), reads use
  revisions, and nothing joins the ledger on the hot path.

## Rejected alternatives

- **Event sourcing with the ledger as the event store.** The ledger records metadata
  changes. The bulk data changes are generation replacements (ADR-0005) that no ledger
  should carry row by row.
- **A hash chain inside the database.** It serializes every audited write and proves
  nothing against the database owner, who can recompute every hash. Tamper evidence that
  resists the owner is a signed checkpoint exported outside the database on a schedule;
  build it when a user states the requirement.

## What would show it wrong

- The application role completing an `UPDATE` or `DELETE` on `audit_logs` or one of its
  partitions (`backend/tests/test_audit.py`).
- A multi-second audit insert when the measurement in
  `docs/performance/audit-contention.md` is rerun.
- The run status transition count on alpha after the loader goes through the writers: it
  must be 540 or more.

## Reversibility

Low by design. An append-only ledger that can be reversed is not one.
