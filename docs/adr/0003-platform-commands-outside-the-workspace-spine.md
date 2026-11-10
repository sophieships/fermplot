# ADR-0003: Platform commands run outside the workspace runner

Date: 2026-10-24, revised 2026-11-09 (#1981). Status: decided; the runner was added in
PR #1463 (`run_platform_command`, `services/platform_commands.py`). Settings, unit, metric,
user and access-request writes run on it.

## Context

**Platform data** is what no workspace owns: settings, units, metrics, user accounts and
access requests. The receipt table's `workspace_id` is not nullable. Forcing platform
writes through the workspace runner would need either a made-up workspace or a nullable
receipt owner, and either one leaks a global write into every per-workspace audit query.
These writes are rare and are made by platform admins. On alpha in five weeks: 39 metric
updates, 1 unit, 2 rate units, 3 access reviews.

## Decision

A second, smaller runner with no receipt. Like the workspace runner, it runs the handler
under the command budget and a live authority check, and the handler never commits.
`run_platform_command` applies the route's error policy around
`execute_platform_command`, which in one transaction: applies the command budget, takes an
optional transaction-scoped advisory lock the caller supplies, re-checks live platform-admin
authority against the `users`, `user_sessions` and admin grant rows, runs the handler,
which stages the change and one global audit row, and commits.

Two functions commit a transaction on behalf of a route, and the session-commit gate
(`scripts/check_session_commits.py`, `make lint-session-commits`) names only these two as
sanctioned:

- `_execute_command` (`services/command_receipts.py`), the workspace runner of ADR-0002.
  Routes reach it through `run_scoped_command` (`api/command_routes.py`) or one of its
  two wrappers: `run_command` in the same module, for run-scoped commands, and
  `run_queue_command` (`api/ingestion_queue.py`), for commands that queue ingestion work,
  which turns a violation of the one-active-generation-per-source index into
  `409 ingestion_already_active`.
- `execute_bounded_command` (`services/platform_commands.py`), one transaction under the
  command budget that commits once and writes no receipt. Two runners use it.
  `execute_platform_command`, reached through `run_platform_command`, adds the live
  platform-admin check above. `run_credential_command` (`api/credential_commands.py`)
  adds no authority check, no receipt and no `Idempotency-Key`; its handler re-checks
  the credential it was given. Sign-in, sign-out, session refresh, demo sign-in, the
  access request, invite acceptance and both password-reset steps run on it.

Every other commit under `backend/app` is a line in `backend/session-commit-allowlist.txt`,
one line per commit call: the transaction fences of the workers and the corpus loader,
the maintenance commands under `db/`, and the request-path commits that have not moved
onto a runner. The gate fails a commit the list does not name, and the list only shrinks.

## Rejected alternatives

- **One runner with an optional workspace.** Every workspace guard (visibility, membership
  lock, the generic `404` for objects in another workspace) would become conditional, and the receipt table would need a
  nullable owner that every per-workspace query must then exclude.
- **No runner for platform writes.** The state before PR #1463: `PUT /api/units/{id}` and
  `PUT /api/settings/{key}` committed in the handler with an audit row written by hand. The
  audit row and the change could diverge on failure.

## What would show it wrong

- A platform write that needs replay. Today no client retries one. A bulk catalogue import
  that did would make the "no receipt" half wrong. The fix would be a receipt with a null
  owner for platform operations only, not a merge of the runners.
- An audit row about a workspace-owned target whose workspace is missing or different. A
  platform command that touched a workspace-owned row would show up here. Invariant W9 in
  `docs/evidence/2026-10-24-architecture-assessment.md` counts these; alpha had 0.

## Reversibility

High. The platform runner is one module; folding it into the workspace runner is a day
of work once the receipt-owner question is answered.
