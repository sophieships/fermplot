# ADR-0002: Each workspace write is a command on one runner, and only the runners commit

## Problem

Most write routes checked the role of the principal once, when the request arrived. The
handler then wrote its rows and an audit entry, and committed by itself. Thus a
membership that was removed during the request did not stop the commit. On alpha, these
routes had written 2,200 audit entries and no receipt. The corpus loader had made 540
runs with no audit entry for their status.
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite".)

## Decision

- Each workspace write from a request is a command on the workspace runner.
- The runner does each step in one transaction. It locks the idempotency key, reads the
  membership again, checks that the target is visible and checks the capability. Then it
  looks for a stored receipt, runs the handler, stores the receipt and commits.
- The handler does only the domain work. It prepares its rows and its audit entry, and it
  never commits.
- Each workspace write needs an idempotency key. A run command returns its receipt with
  the data revision of the run.
- Each command runs under one time budget. Work that needs more time is a job.
- Only the runners commit. A check in CI fails each other commit that a list does not
  name, and the list only gets shorter. The few request writes that cannot use the
  runner, such as the response preview, are on that list.

Rule: `docs/contracts/workspace-writer-inventory.md`, "Workspace commands" and "Commits
outside the runners".

## Rejected options

- **Two write models by type of data.** Operational writes, such as upload and run
  details, would use a lighter path. The faults were in exactly those writes.
- **A command function in the database** that takes the lock, checks access and writes
  the receipt. It helps only when a second application writes to the database. The MCP
  server writes through the HTTP API, and the other writers run in the same Python code.
- **A helper that wraps each commit.** It keeps commits in many files. The aim is fewer
  places that commit.

## What would show it wrong

- The runner makes a small write slow. On alpha, the median command with a receipt took
  well under one second (same evidence file).
- The handlers lose tests when they move onto the runner. Compare the mutation scores in
  `docs/evidence/2026-10-24-mutation-scores-run-slice.md`.
- A new agent cannot find the steps from browser hook to receipt.
  `docs/evidence/2026-10-24-cold-agent-benchmark.md` measured 29 turns, against 14
  before the runner.

## Cost to reverse

High. A handler gets its ids, its body and the command context as arguments, so it can
move back to a route. But clients depend on the receipt and the idempotency key.
