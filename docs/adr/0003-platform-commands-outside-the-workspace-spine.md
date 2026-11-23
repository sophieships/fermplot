# ADR-0003: Platform and credential commands use their own runners, which store no receipt

## Problem

Settings, units, metrics, user accounts and access requests belong to no workspace. Each
receipt belongs to one workspace. To put these writes on the workspace runner, fermPlot
would need a false workspace or a receipt with no owner. Either one would put a global
write into the audit queries of each workspace.

Before this decision, the unit and settings routes committed by themselves and wrote
their audit entry by hand. A failure could store the change without its audit entry.
These writes are rare: in five weeks on alpha, platform admins made 39 metric updates,
3 unit changes and 3 access request reviews.
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite".)

## Decision

- A write to platform data is a command on the platform runner. The runner has no
  workspace to lock and stores no receipt.
- In one transaction under the command time budget, the platform runner takes the lock
  that the route gives, if any. It checks that the principal is a platform admin now. It
  runs the handler and commits once.
- The handler prepares the change and one audit entry, and never commits.
- Sign-in, sign-out, session refresh, demo sign-in, a request for access, invite
  acceptance and password reset use a third runner, the credential runner. It has the
  same transaction and budget. It has no authority check, no receipt and no idempotency
  key. Its handler checks the credential that it received.

Rule: `docs/contracts/workspace-writer-inventory.md`, "Platform commands" and
"Credential commands".

## Rejected options

- **One runner with an optional workspace.** The membership lock, the visibility check
  and the generic `404` would each become conditional. Each query of the receipts of a
  workspace would have to exclude the receipts with no owner.
- **No runner for platform writes.** The audit entry and the change could disagree after
  a failure.

## What would show it wrong

- A second platform write needs safe retries. Access request approval already needs
  them, and it stores the idempotency key on the access request. A receipt with no
  workspace, for platform commands only, would then be cheaper than more special cases.
- An audit entry about data that a workspace owns has no workspace or a different
  workspace. That would show a platform command that changed workspace data. On alpha,
  invariant W9 in the same evidence file counted zero.

## Cost to reverse

Low. The platform runner is one module. A merge into the workspace runner needs a
decision about the owner of a platform receipt first.
