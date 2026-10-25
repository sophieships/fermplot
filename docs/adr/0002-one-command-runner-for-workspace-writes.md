# ADR-0002: One command runner for every workspace write

Date: 2026-10-24. Status: decided; the run writers moved on `assess/31-run-slice`,
48 routes remained on the older shape at the base commit `ec08db56`.

## Context

Two write shapes coexisted. `run_scoped_command` (`backend/app/api/command_routes.py`) runs
a handler inside one transaction after a `pg_advisory_xact_lock` on
(workspace, principal, operation, key), a live re-check of the caller's membership and
role, a visibility check inside the lock, receipt replay, and a receipt row; the runner
owns the commit. The older shape takes authority at admission with
`Depends(require_workspace_*)`, writes, logs an audit row by hand and calls `db.commit()`
in the handler. A third shape appeared in October: `services/run_archive.py` committed
inside a service.

The older shape has three observable defects on alpha: a membership revoked mid-request
still commits; an upload retried after a lost response creates a second run; the 540
corpus runs carry no lifecycle audit row at all.

## Decision

Every workspace write enters through `run_scoped_command`. The handler receives a
`CommandContext`, stages its rows and audit entry, and returns a `CommandResult`; it never
commits. `require_workspace_*` dependencies stay as the route's role gate and nothing else.

Rules that come with it:

- `Idempotency-Key` is required on every workspace write. A replay answers the committed
  receipt; the same key with a different request body is `409 idempotency_key_mismatch`.
- A write that creates or changes a run-scoped object returns the receipt with
  `result.data_revision`; `DELETE /api/runs/{id}` therefore answers `200` with a receipt,
  not `204`.
- Operations with no capability gate are named in one allow-list
  (`UNGATED_OPERATIONS`, `services/command_receipts.py`); that list is the only way a
  scoped command runs ungated.
- Only the two runners (`run_scoped_command`, `run_platform_command`) and the worker fences
  commit. A `db.commit()` anywhere else in `app/` is a defect. An import contract cannot see
  a method call, so this is a grep gate in `scripts/`, not an import-linter contract.
- The per-command budget (statement timeout 15 s, lock wait 5 s) is a parameter of the
  runner. An operation that needs more declares it and says why in its contract
  (readiness H-2 with Sophie's B-2 note).
- `POST /api/analysis-runs` is retired after plan D6, not migrated (Sophie's verdict on F-3).

## Rejected alternatives

- **Two write models by data class** (authored evidence on the runner, "operational" writes
  on the light path). The split is exactly where the defects are: upload admission and run
  metadata are the operational writes, and they are the ones with no replay safety.
- **A database-side command function** (PL/pgSQL takes the lock, checks authority, writes
  receipt and audit). Wins only when a second application writes without the Python app;
  today the MCP server forwards to HTTP and the corpus loader is the one direct writer,
  which ADR-0007 brings onto the product writers.
- **A commit-or-rollback helper** (readiness helper 1). It sanctions commits in 39 files.
  The rule is fewer committers, not a nicer commit.

## What would show it wrong

- The runner's fixed cost (four FOR SHARE locks, the budget) measured on upload admission.
  Alpha's 204 receipts show p50 well under a second; upload admission is one row. If a
  bulk admission needs more than the budget, it becomes a job, not an exception to the rule.
- Mutation score on the slice modules (`services/run_commands.py`, the run routes) against
  the base's `endpoints/runs.py` plus `run_archive.py`, run on the runner host. A lower score
  after the move means the handlers lost tests, not that the shape is wrong, but it is the
  number to watch.
- The import-contract ignore count: 50 before the slice, 50 after. A rise means the move
  pulled a wrong-way import.

## Reversibility

Medium. A handler on the runner is a pure function of `(db, context, ids, body)`; moving it
back to a route is mechanical. The receipt rows and the `Idempotency-Key` requirement are
API surface that clients depend on once shipped, so the direction is one-way in practice.
