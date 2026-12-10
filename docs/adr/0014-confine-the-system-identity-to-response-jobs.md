# ADR-0014: Confine the system identity to response jobs

## Problem

A software or input change can make a published response stale even when no
scientist opens the experiment. Refreshing it requires access to the workspace
where its data and results live.

## Decision

fermPlot uses a system identity for response refresh. Least privilege limits its
authority to one operation and the jobs that operation queues. Fail-safe defaults
give it no API key or membership and require an active identity and workspace.
Complete mediation checks that authority on admission, replay, and execution.

A receipt and audit row account for each admission. A separate audit transaction
records a refusal after the command rolls back. [Saltzer and Schroeder, The Protection
of Information in Computer Systems (1975)](https://web.mit.edu/Saltzer/www/publications/protection/).

Rule: `docs/contracts/scientific-response-jobs.md`, "Response authoring, recompute, and refresh",
and `docs/contracts/workspace-ownership.md`.

The [response jobs contract](../contracts/scientific-response-jobs.md#response-authoring-recompute-and-refresh)
specifies worker authority.

## Rejected options

- Reuse a scientist's account. Refresh could stop when the scientist leaves, and
  attribution would assign fermPlot's action to a person.
- Give an integration a role in every workspace. The role would grant access
  beyond response jobs and would require a grant in each workspace.

## What would show it wrong

A system command outside response refresh succeeds, or a queued system job
publishes after an operator deactivates the identity.

## Cost to reverse

Another authority design would need to replace admission and worker checks while
preserving attribution on existing receipts and audit rows.
