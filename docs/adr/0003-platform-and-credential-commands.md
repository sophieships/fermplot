# ADR-0003: Platform and credential writes use one global runner

## Problem

Platform data belongs to no workspace. Examples include settings, the shared catalogs,
user accounts and access requests. An access request is what a person with no account sends to ask for
one. Each receipt belongs to one workspace. To put these changes on the workspace runner
(ADR-0002), fermPlot would need a false workspace or a receipt with no workspace. Each
list of the changes in one workspace would then have to leave out the changes to
platform data.

Before this decision, the routes for units and settings committed by themselves and
wrote their audit entry with separate code. A failure could store the change without
its audit entry. These changes are rare. Alpha is the test deployment of the team. In five
weeks on alpha, platform admins made 39 metric updates, 3 unit changes and 3 reviews of
access requests (`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that
the ADRs cite").

## Decision

- `run_global_command` in `services/global_commands.py` runs platform and credential
  writes in one transaction, with the same time limit as a workspace command. It
  commits once and stores no receipt or idempotency key of its own.
- Platform writes use admitted platform-admin authority and can take a lock to
  serialize writes to the same catalog or to user accounts. Contention answers
  `409 command_busy`. The operation name lets the runner audit a system identity's
  refused attempt.
- Credential handlers verify the password, token or link when one is required.
  Contention answers `503 auth_service_busy` and other database errors answer `503`.
  A refresh handler can commit a revocation before returning its refusal.
- Each handler stages its change and any required audit rows in the same transaction.
  A settings update that changes nothing adds no row.

Rule: `docs/contracts/workspace-writer-inventory.md`, "Platform commands" and
"Credential commands".

## Rejected options

- **One runner with an optional workspace.** The membership check, the visibility check
  and the "not found" answer would each run only when a workspace exists. Each list of
  the receipts of a workspace would have to leave out the receipts with no workspace.
- **No runner for platform changes.** After a failure, the stored change and its audit
  entry could disagree.

## What would show it wrong

- A second platform change needs safe retries. Approval of an access request already
  needs them, and it stores the idempotency key on the access request itself. A receipt
  with no workspace, for platform commands only, would then cost less than more special
  cases.
- An audit entry about workspace data names no workspace, or names a different
  workspace. That would show that a platform command changed workspace data. On alpha,
  the check for this found zero such entries (W9 in the same evidence file).

## Cost to reverse

Low. The global runner is one module. To merge it into the workspace runner, the team
must first decide which workspace holds a global receipt.
