# ADR-0009: Each command that changes data adds to the audit trail, and the application cannot change an entry

## Problem

A database trigger linked each audit entry to the entry before it with a hash. A hash
is a fingerprint that the trigger calculated from the content. A changed entry would
break the chain of hashes.

To add an entry, a transaction held one shared row until the transaction ended. Thus
each change that added an audit entry waited for the others. With four ingestions at
the same time, the longest wait for one audit entry was 47.191 s. Audit entries took
60 % of the time of the attempts (`docs/performance/audit-contention.md`).

No code read the hashes. A person who can write to the database can also calculate each
hash again, so the chain proved nothing against that person. The corpus loader, a script
that loads synthetic runs in bulk, added no audit entries for its runs
(`docs/evidence/2026-10-24-architecture-assessment.md`).

## Decision

- Each command that changes data adds its entries to the audit trail, in the transaction
  that commits the change. An entry holds the changed fields before and after the change.
- A command that changes nothing adds no entry.
- The database account of the application can add and read audit entries. It cannot
  change or delete them.
- An audit entry does not wait for other audit entries. The one exception is a second
  entry for the same event, which has the same audit key.
- The audit trail is evidence for people. fermPlot shows it to admins and puts it in
  the run export of an admin. No plot, calculation or retry uses it. A retry uses the
  receipt, and the browser uses the data revision (ADR-0001).

Rule: `docs/contracts/workspace-writer-inventory.md`, "Audit trail".

## Rejected options

- **A chain of hashes inside the database.** This was the earlier decision. It made each
  change wait, and a person who controls the database can calculate each hash again. A
  record that this person cannot change must be a signed copy outside the database.
  fermPlot has none, and a request from a customer is the reason to build one.
- **The audit trail as the list of events from which fermPlot builds the current
  data.** The audit trail holds one entry for each change. A new generation replaces
  many readings at once (ADR-0005), and its entry does not list the readings.

## What would show it wrong

- The database account of the application completes an `UPDATE` or a `DELETE` on
  `audit_logs` or on one of its partition tables (`backend/tests/test_audit.py`).
- An audit entry waits more than one second when the measurement in
  `docs/performance/audit-contention.md` runs again.
- A command changes data and adds no audit entry.

## Cost to reverse

Low. The rule is one database command (`REVOKE`). fermPlot runs it again each time it
sets the permissions of its database account. A signed copy outside the database, if
the team adds one, needs no change to the stored entries.
