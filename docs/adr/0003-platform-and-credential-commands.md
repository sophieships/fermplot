# ADR-0003: Changes to platform data and to credentials use their own runners, which store no receipt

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

- A change to platform data is a command on the platform runner. The runner stores no
  receipt, because no workspace can hold it.
- The platform runner does its steps in one transaction, with the same time limit as a
  workspace command. The request's admission check supplies platform-admin authority.
  The runner runs the handler and commits once.
- HTTP writes to the metric catalog take turns. So do user administration writes.
- The handler prepares the change and its audit entries. A settings update that
  changes nothing adds no entry. The runner commits.
- Sign-in, sign-out, session refresh, demo sign-in, an access request, acceptance of an
  invite and password reset use a third runner, the credential runner. It has the same
  transaction and time limit. It checks no role, and it stores no receipt and no
  idempotency key of its own. Its handler checks the credential that the person sent, such as a
  password or an invite link.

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

Low. The platform runner is one module. To merge it into the workspace runner, the team
must first decide which workspace holds a platform receipt.
