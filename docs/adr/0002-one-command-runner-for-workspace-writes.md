# ADR-0002: Each change to workspace data is a command on one runner, and only the runners commit

## Problem

Most routes that changed data previously wrote rows and audit entries and committed independently.

On alpha, the test deployment of the team, these routes had written 2,200 audit entries
and no receipt. Without a receipt, a retry could apply a change twice. The corpus
loader, a script that loads synthetic runs in bulk, had made 540 runs with no audit
entry for their status
(`docs/evidence/2026-10-24-architecture-assessment.md`, "Counts from alpha that the ADRs
cite").

## Decision

- Workspace commands share one runner (`run_scoped_command`). Platform catalog and credential writes use one global runner (`run_global_command`) in a single bounded transaction without workspace receipts.
- The request's admission check supplies the workspace and role, including the ceiling
  for a delegated credential. A change to the caller's access takes effect on the next
  request. Workspaces are teams within one organization (ADR-0011), so an admitted
  request can finish even when the caller loses access while it runs. A worker checks
  current authority with plain reads because its job can run long after admission.
- Credential issuance checks current membership and locks the workspace and holder
  until commit so a concurrent revocation can account for the lasting grant.
- The runner commits the handler's work and its receipt in one transaction. Some
  commands check for replay and prepare their inputs first. The runner's checks
  give these results:
  - Two copies of one request wait for each other, and only one of them changes data.
  - A scoped lookup for an object that the person cannot see answers "not found".
  - A person whose role does not allow the change gets a refusal.
  - A matching retry can recover a committed receipt without applying the change again.
- After the checks, the runner calls the handler, stores the receipt and commits.
- The handler is the code for one type of change. It prepares its rows and its audit
  entries, and it never commits.
- Each receipt has an idempotency key. A command that changes a run returns its
  receipt with the data revision of the run (ADR-0001).
- Each command has a time limit, 15 seconds by default. When a command passes the
  limit, fermPlot changes nothing and tells the client to try again. Longer work, such
  as a response calculation, runs in the background as a job.
- A command's runner owns its commit. An automatic check counts commits in backend
  application code outside the runners. An allowlist records exceptions such as
  response preview admission.

Rule: `docs/agents/write-path.md` and `backend/session-commit-allowlist.txt`.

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
