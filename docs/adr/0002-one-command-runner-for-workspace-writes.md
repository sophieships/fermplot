# ADR-0002: Each change to workspace data is a command on one runner, and only the runners commit

## Problem

To commit is to make a change permanent in the database. Most routes that change data
checked the role of the principal once, when the request arrived. The route then wrote
its rows and an audit entry, and committed by itself. Thus the change succeeded even
when the person lost access to the workspace during the request.

On alpha, the test deployment of the team, these routes had written 2,200 audit entries
and no receipt. Without a receipt, a retry could apply a change twice. The corpus
loader, a script that loads synthetic runs in bulk, had made 540 runs with no audit
entry for their status
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite").

## Decision

- Each change to workspace data that a request makes is a command. One piece of code,
  the workspace runner, runs every command.
- The runner does all its steps in one transaction, so a failure at any step changes
  nothing. Its checks give these results:
  - Two copies of one request wait for each other, and only one of them changes data.
  - A person who lost access during the request cannot complete the change.
  - An object that the person cannot see answers "not found".
  - A person whose role does not allow the change gets a refusal.
  - A retry gets the stored receipt, and the data does not change again.
- After the checks, the runner calls the handler, stores the receipt and commits.
- The handler is the code for one type of change. It prepares its rows and its audit
  entries, and it never commits.
- Each command needs an idempotency key. A command that changes a run returns its
  receipt with the data revision of the run (ADR-0001).
- Each command has a time limit, 15 seconds by default. When a command passes the
  limit, fermPlot changes nothing and tells the client to try again. Longer work, such
  as a response calculation, runs in the background as a job.
- Only the runners commit. An automatic check of each code change fails any other
  commit, unless a list names it. The list only gets shorter. It names the few changes
  from a request that cannot use the runner, such as the response preview.

Rule: `docs/contracts/workspace-writer-inventory.md`, "Workspace commands" and "Commits
outside the runners".

See also the idempotency key rule in `docs/contracts/conventions.md`.

## Rejected options

- **Two ways to change data, by type of data.** Operational changes, such as an upload
  or an edit of run details, would use a lighter way with fewer checks. The faults were
  in exactly those changes.
- **A function in the database** that locks, checks access and stores the receipt. This
  helps only if a second program writes directly to the database. The connection for AI
  assistants (the MCP server) sends its changes to the fermPlot server. The other
  programs, such as the ingestion worker, run the same Python code.
- **A helper around each commit.** Commits stay in many files. The aim is fewer places
  that commit.

## What would show it wrong

- The runner makes a small change slow: the median command takes more than one second
  on alpha. The measured median of 204 commands was well under one second (same
  evidence file).
- The tests catch a smaller share of planted faults after a handler moves onto the
  runner. The measured share for the backend rose from 40.1 % to 69.9 %
  (`docs/evidence/2026-10-24-mutation-scores-run-slice.md`).
- An agent that has not seen the code cannot name the steps from the browser to the
  receipt. In `docs/evidence/2026-10-24-cold-agent-benchmark.md`, the agent named them
  correctly in 29 turns. Before the runner, the correct answer was shorter and took 14
  turns.

## Cost to reverse

High. A handler can move back into a route easily. But clients depend on the receipt
and on sending the same key when they retry.
