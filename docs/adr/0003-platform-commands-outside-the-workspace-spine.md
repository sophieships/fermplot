# ADR-0003: Platform commands run outside the workspace spine

Date: 2026-10-24. Status: decided; delivered by PR #1463 (`run_platform_command`,
`services/platform_commands.py`), recorded in
`docs/contracts/workspace-writer-inventory.md` "Platform commands (2026-10-22)".

## Context

Settings, units, metrics, users and access requests are global: no workspace owns their
rows, and `command_receipts.workspace_id` is non-null. Forcing them through the workspace
runner would mean a synthetic workspace or a nullable receipt owner, and either leaks a
global write into tenant-scoped audit queries. These writes are rare (alpha: 39 metric
updates, 1 unit, 2 rate units, 3 access reviews in five weeks) and taken by platform admins.

## Decision

A second, smaller runner with the same executor contract and no receipt:
`run_platform_command` applies the route's error policy around `execute_platform_command`,
which in one transaction runs the command budget, takes the serializer the writer passes
(transaction-scoped only), re-checks live platform-admin authority against the `users`,
`user_sessions` and admin grant rows, runs the handler, writes one global audit row and
commits. There are exactly two sanctioned write paths in the application, and every
`db.commit()` outside them and the worker fences is a defect (ADR-0002).

## Rejected alternatives

- **One runner with an optional workspace.** Every workspace guard (visibility, membership
  lock, hidden references) would become conditional, and the receipt table would need a
  nullable owner that every tenant query must then exclude.
- **No runner for platform writes.** The pre-#1463 state: `PUT /api/units/{id}` and
  `PUT /api/settings/{key}` committed in the handler with an audit row written by hand.
  The audit row and the change could diverge on failure.

## What would show it wrong

- A platform write that needs replay. Today none is retried by a client; a bulk catalogue
  import that is would make the "no receipt" half wrong, and the fix is a receipt with a
  null owner for platform operations only, not a merge of the runners.
- Probe W9 (an audit row about a workspace-owned target carries that workspace): a platform
  command that touches a workspace-owned row would show up here. Alpha: 0.

## Reversibility

High. The platform executor is 1 module and 5 routes; folding it into the workspace runner
is a day of work if the receipt-owner question is answered.
