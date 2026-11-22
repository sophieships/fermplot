# ADR-0002: One command runner for every workspace write

Date: 2026-10-24, revised 2026-11-09 (#1981) and 2026-11-22 (#1994). Status: decided;
the five run writers moved in PR #1485. At the slice base `ec08db56`, 48 routes remained
on the older shape.

## Context

A **write shape** is the sequence of steps a route takes to change data. Two shapes
coexisted.

The newer shape is `run_scoped_command` in `backend/app/api/command_routes.py`. It runs a
**handler**, the function that does the domain work, inside one transaction, after these
steps: an advisory lock on (workspace, principal, operation, key); a fresh read of the
caller's membership and role; a visibility check inside the lock; a replay check against
stored receipts. It then stores a receipt and commits. The **runner** owns the commit.

The older shape checks the caller's role once, when the request arrives, through a
`Depends(require_workspace_*)` dependency. The handler then writes, logs an audit row by
hand and calls `db.commit()` itself. A third shape appeared in October: a service module,
`services/run_archive.py`, committed on its own.

The older shape had three observable defects on alpha. A membership revoked during a
request still committed. An upload retried after a lost response created a second run. The
540 corpus runs carried no lifecycle audit row at all.

## Decision

Every workspace write enters through `run_scoped_command`. The handler receives a
`CommandContext`, stages its rows and its audit entry, and returns a `CommandResult`. It
never commits. The `require_workspace_*` dependencies stay as the route's role gate and do
nothing else.

Rules that come with it:

- `Idempotency-Key` is required on a command that creates an object or whose repeat could
  store what the first request did not, and a route without it answers
  `422 idempotency_key_required`. Any other command takes the key when sent and otherwise
  runs under one the runner mints, so it still writes its receipt;
  `docs/contracts/conventions.md` ("Idempotency keys") has the rule that sorts the two. A
  replay answers the committed receipt. The same key with a different request body is
  `409 idempotency_key_mismatch`.
- A write that creates or changes a run-scoped object returns the receipt with the new
  `data_revision`. `DELETE /api/runs/{id}` therefore answers `200` with a receipt, not `204`.
- A capability is a deployment-wide switch that turns a group of operations off. An
  operation that no capability can turn off is named in one allow-list,
  `UNGATED_OPERATIONS` in `services/command_receipts.py`. That list is the only way a
  scoped command runs ungated.
- Only the runners commit; ADR-0003 lists them. A commit anywhere else in `app/`,
  including a worker's transaction fence, is named in the allow-list of
  `make lint-session-commits` (`backend/session-commit-allowlist.txt`), which only
  shrinks. An import contract cannot see a method call, so the gate is a script over
  `app/` in `scripts/`, not an import-linter contract.
- The per-command budget (statement timeout 15 s, lock wait 5 s) is a parameter of the
  runner. An operation that needs more declares it and says why in its contract.

## Rejected alternatives

- **Two write models by data class**, authored evidence on the runner and "operational"
  writes on a light path. The split falls exactly where the defects are: upload admission
  and run metadata are the operational writes, and they are the ones with no replay safety.
- **A database-side command function** in PL/pgSQL that takes the lock, checks authority
  and writes the receipt and audit row. It wins only when a second application writes
  without the Python app. The MCP server forwards to HTTP, and the corpus loader is the one
  direct writer, which ADR-0007 brings onto the product writers.
- **A commit-or-rollback helper** that wraps `db.commit()`. It sanctions commits in 39
  files. The rule is fewer committers, not a nicer commit.

## What would show it wrong

- The runner's fixed cost measured on upload admission. The 204 receipt rows on alpha
  show a median well under one second, and upload admission is one row. If a bulk admission needs more than
  the budget, it becomes a job, not an exception to the rule.
- The mutation score of the moved handlers against the base, recorded in
  `docs/evidence/2026-10-24-mutation-scores-run-slice.md`. A lower score after a move means
  the handlers lost tests, not that the shape is wrong, but it is the number to watch.
- The import-contract ignore count: 50 before the slice, 50 after. A rise means a move
  pulled in a wrong-way import.

## Reversibility

Medium. A handler on the runner is a pure function of `(db, context, ids, body)`; moving it
back to a route is mechanical. The receipt rows and the `Idempotency-Key` requirement where
it applies are API surface that clients depend on once shipped, so the direction is
one-way in practice.
