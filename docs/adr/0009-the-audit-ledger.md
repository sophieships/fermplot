# ADR-0009: Each command that changes data adds to the audit trail, and the application cannot change an entry

## Problem

A database trigger linked each audit entry to the entry before it with a hash. Each audit
insert held one shared row until its transaction ended, so each audited write waited for
the others. With four concurrent ingestions, the longest audit insert took 47.191 s, and
audit inserts took 60 % of the time of the attempts
(`docs/performance/audit-contention.md`).

No code read the hashes. A person who can write to the database can also calculate each
hash again, so the chain proved nothing against that person. The corpus loader added no
audit entries for its runs (`docs/evidence/2026-10-24-architecture-assessment.md`).

## Decision

- Each command that changes data adds its entries to the audit trail, in the transaction
  that commits the change. An entry holds the changed fields before and after the change.
- A command that changes nothing adds no entry.
- The database role of the application can add and read audit entries. It cannot change
  or delete them.
- An audit insert does not wait for other audit inserts.
- The audit trail is evidence for people. fermPlot shows it to admins and puts it in the
  run export. No product read and no retry uses it: a retry uses the receipt, and a read
  uses the data revision.

Rule: `docs/contracts/workspace-writer-inventory.md`, "Audit trail".

## Rejected options

- **A hash chain inside the database.** This was the earlier decision. It made each
  audited write wait, and the owner of the database can calculate each hash again. A
  record that the owner cannot change must be a signed checkpoint outside the database.
  fermPlot adds one when a user asks for it.
- **The audit trail as the store of events from which fermPlot rebuilds the state.** The
  audit trail records changes to metadata. A generation replaces many readings at once
  (ADR-0005), and no audit trail must hold them one by one.

## What would show it wrong

- The database role of the application completes an `UPDATE` or a `DELETE` on
  `audit_logs` or one of its partitions (`backend/tests/test_audit.py`).
- An audit insert takes more than one second when the measurement in
  `docs/performance/audit-contention.md` is done again.
- A command changes data and adds no audit entry.

## Cost to reverse

Low. The privilege is one `REVOKE` that each repair of the application role applies again.
A signed checkpoint, if added later, needs no change to the stored entries.
