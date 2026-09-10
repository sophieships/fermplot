# Docs index

Rules for agents are in `../AGENTS.md`; setup in `../README.md`, `../frontend/README.md`,
`../backend/README.md`, `../docker/README.md`. When a doc and the source disagree, the
source is right; `bash scripts/discover.sh` prints the current state.

## Top level

- `verification-commands.md` — every local and CI verification command, with the working
  directory it runs from and what it checks.
- `pre-v0-1-migration-policy.md` — the frozen schema baseline and the append-only
  migration rules that follow from it.
- `workspace-demo-runbook.md` — rebuilding and checking the local demo workspaces:
  `make acceptance`, seed and reset commands, persona switching, quarantine, orphan files.
- `company-scale-synthetic-data.md` — generating and loading the synthetic company-history
  corpus (12-run preview, 1,000-run full), locally and on the deploy host.
- `testing-speed-lessons.md` — what made `make ci` fast and what did not.

## `contracts/`

Locked decisions. Amend by appending a dated section; never edit an original decision
(`../AGENTS.md`, "Contracts are locked").

- `scientific-workbench.md` — accepted experiment, scientific evidence, publication and delegation boundaries.
- `metric-identity.md` — metric codes, qualifiers, versioning, unit normalisation.
- `measurement-rw.md` — measurement read/write, quality, curation, comparison reads.
- `run-data.md` — `GET /api/runs/{run_id}/data` sparse per-variable series.
- `run-comparison.md` — `POST /api/runs/compare` request/response; fixtures in `fixtures/`.
- `source-interpretation.md` — source timestamp interpretation and run time origin.
- `scientific-specifications.md` — pure scalar specs, methods and input-resolution boundary;
  preliminary scientist review remains pending.
- `scientific-unit-evidence.md` — generation-pinned source units and shared exclusion decisions.
- `scientific-response-jobs.md` — trusted pilot plans, response versions, recompute admission,
  contained attempts and the conditional current-result pointer.
- `scientific-queries.md` — the shared series preparation service and the typed
  `POST /api/scientific-queries[/estimate]` budgets and refusals.
- `artifacts.md` — the immutable artifact graph, its four kinds, the canonical JSON
  profile, three-axis freshness and the materialization commands; shared payload
  fixtures in `fixtures/artifact-payloads/`.
- `boards.md` — the editable board graph, `current`/`pinned` item bindings and the
  narrative citation pins that only an explicit rebind moves.
- `screening-import.md` — the two declared screening modes, the plate CSV, preview retention,
  all-or-nothing commit and the fenced publication.
- `report-publication.md` — immutable document-board editions, the shared frozen
  publication manifest, the human publish command and the Reports reads.
- `ingestion-worker.md` — ingestion lease, retry, replay, asynchronous upload.
- `workspace-ownership.md` — workspace ownership and authorisation boundary.
- `workspace-writer-inventory.md` — per-writer workspace duties for every database writer.
- `workspace-route-permissions.json`, `workspace-read-scopes.json` — the route
  classification a contract test checks against the OpenAPI schema.
- `local-mcp.md` — the local stdio MCP adapter: pinned SDK and protocol, the eight
  tools, refusal shape and lost-response recovery; `mcp/` holds its generated
  `tools.json` and `agent-guide.md` (`make mcp-guide`).

## `ops/`

- `workbench-capabilities.md` — default-off feature gates and live session discovery.

- `pilot-catalogue.md` — explicit catalogue snapshots and validation of reviewed pilot units.
- `scientific-readiness.md` — historical inventory, reviewed containment/admission and queued repair.
- `response-runtime.md` — the Linux response supervisor/watchdog service, recovery and the
  containment lane.
- `retained-storage.md` — measured retained-volume capacity and reviewed workspace allowances.

- `deploy-production.md` — `beta.fermplot.com`: topology, host prep, image publishing,
  first and routine deploys, TLS, rollback, backups, cost checklist, corpus load.
- `audit-partitions.md` — audit-log partition maintenance.
- `ingestion-worker-liveness.md` — read-only worker diagnostics, bounded cancellation design,
  and the reproducible audit-contention experiment.
- `scientific-data-rollout-20260905.md` — full-chain rehearsal, reviewed canonical-unit
  plan, historical assay repair, maintenance and recovery.
- `scientific-workbench-rollout.md` — the R2 workbench release: pinned versions, the
  `response-runtime` topology change, the drained-window operator sequence, capacity
  bounds and what remains open before certification. Reconciled 2026-09-06 with beta's
  real state (still at the frozen baseline, 27 revisions behind).
- `m1-replacement-deployment.md` — moving beta from `7b170d3`/revision 0001 to the M1
  candidate: measured destination, disk arithmetic for the `0017` rewrite, the in-place
  and replacement strategies with rollback, consistency rules and the readiness
  checklist.

## `performance/`

Measurement evidence. Do not restructure the data.

- `run-discovery-explain.md` — query plans for run discovery at 1,000 runs.
- `database-baseline.md` — read-only database cost baseline and plan workflow.
- `same-dataset-baseline.md` — 12-run storage, API, ingestion, plan and connection numbers.
- `bounded-run-data.md` — bounded run-data and comparison timings, retained-row plans.
- `audit-contention.md` — measured concurrent ingestion and global audit append waits.

## `design/`

`design/README.md` — the redesign's design system: exported tokens, brand assets, and the
screen exports the implemented surfaces were built from.
