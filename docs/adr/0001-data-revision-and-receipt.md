# ADR-0001: A data revision shows whether a copy of run data is current, and a receipt lets the server recognize a retry

## Problem

The browser keeps copies of what it fetched, so that a page opens fast. It must know
when a copy is old. It had three signs:

- the data revision of a run;
- a counter on each experiment that increases at each change to the experiment;
- a code that the server sends with the run record and that changes when the record
  changes (an `ETag`).

The run record is the name, the status and the other details of a run. The run data is
what a plot or a calculation uses: the observations, the events and the phases. The
browser kept the two in separate stores, which could disagree.

A client that gets no answer to a change sends the change again. The server must then
see that it is the same change. A receipt is the stored answer to one accepted change.

The commands on the workspace runner (ADR-0002) stored a receipt. Forty-eight other
routes that change data stored only an audit entry. On alpha, the test deployment of the
team, they had written 2,200 audit entries and no receipt. For those routes, the server
could not tell a retry from a new request
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite").

## Decision

- The browser stores each copy of run data with the data revision that it came from.
- When a write or a cross-tab message advances the revision, the browser discards
  older readings. A detail refetch can select a new revision while older copies stay
  under their own keys.
- The browser stores one copy of the run record for each run. When it reads the record
  again, it sends the `ETag` of its copy. The server answers "not modified" when
  nothing changed.
- Each accepted workspace command leaves exactly one receipt. The receipt names the
  operation, the idempotency key and the result. For a change to a run, it also holds
  the data revision that the change left. For a change to an experiment, it holds the counter
  of the experiment. The runner supplies a key if the route allows the client to omit it.
- A client that cannot confirm an outcome sends the same command with the same
  idempotency key. If the first attempt committed and the checks still pass, the server
  returns its receipt without applying the change again.
- A refused command changes nothing and leaves no receipt.

Rule: `docs/contracts/run-data.md`, "Data revision and revision-addressed cache", and `docs/agents/write-path.md`, "What each layer guarantees".

The key requirements are in `docs/contracts/conventions.md`.

## Rejected options

- **Use the time of the last change.** That time also changes when a change alters
  nothing that a reader sees. On alpha, 1,110 of 1,116 run updates in the audit trail
  were results of response jobs, and they changed no observation (same evidence file).
- **Use the `ETag` alone.** An `ETag` tells the browser that one copy is current. It
  does not tell the browser which other copies are old.
- **Use the audit entry to recognize a retry.** An audit entry holds no fingerprint of
  the request and no link to the result, so the server cannot answer a retry from it.

## What would show it wrong

- The browser shows run data of revision N after it received revision N+1.
- A receipt names a data revision that is greater than the current data revision of its
  run.
- Two attempts of one command with the same idempotency key both change the data.

## Cost to reverse

Medium. One key factory per resource names cached copies in the browser,
so few places hold the data revision. Receipts are harder to remove: jobs, audit
entries, experiment changes and completion snapshots refer to them.
