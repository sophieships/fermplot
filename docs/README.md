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
- [scientific-regression.md](scientific-regression.md) — the fixed scientific profile,
  failure reports and reviewed baseline updates.
- [scientific-regression-ci-plan.md](scientific-regression-ci-plan.md) — implementation
  scope, acceptance criteria and architectural decisions.
- [response-refresh-history-plan.md](response-refresh-history-plan.md) — accepted
  refresh/history policy, implementation wave and remaining pilot/release gates.
- [metric-definitions-calibration-plan.md](metric-definitions-calibration-plan.md) —
  proposed global presets, scientist-owned revisions, calibration evidence and
  focused implementation commit sequence.
- `testing-speed-lessons.md` — what made `make ci` fast and what did not.

## `contracts/`

Locked decisions. Amend by appending a dated section; never edit an original decision
(`../AGENTS.md`, "Contracts are locked").

- [scientific-workbench.md](contracts/scientific-workbench.md) — accepted product boundaries and cross-cutting decisions;
  per-area contracts below define each workflow.
- [study-planning.md](contracts/study-planning.md) — study design, lifecycle, execution bindings and retained history.
- [metric-identity.md](contracts/metric-identity.md) — metric codes, qualifiers, versioning, unit normalisation.
- [measurement-rw.md](contracts/measurement-rw.md) — measurement read/write, quality, curation, comparison reads.
- [run-data.md](contracts/run-data.md) — `GET /api/runs/{run_id}/data` sparse per-variable series.
- [run-comparison.md](contracts/run-comparison.md) — `POST /api/runs/compare` request/response; fixtures in `fixtures/`.
- [source-interpretation.md](contracts/source-interpretation.md) — source timestamp interpretation and run time origin.
- [scientific-specifications.md](contracts/scientific-specifications.md) — pure scalar specs, methods and input-resolution boundary;
  preliminary scientist review remains pending.
- [scientific-unit-evidence.md](contracts/scientific-unit-evidence.md) — generation-pinned source units and shared exclusion decisions.
- [retained-scientific-inputs.md](contracts/retained-scientific-inputs.md) — immutable checksummed input manifests, reservations and replay.
- [scientific-response-jobs.md](contracts/scientific-response-jobs.md) — trusted pilot plans, response versions, recompute admission,
  contained attempts and the conditional current-result pointer.
- [scientific-queries.md](contracts/scientific-queries.md) — the shared series preparation service and the typed
  `POST /api/scientific-queries[/estimate]` budgets and refusals.
- [artifacts.md](contracts/artifacts.md) — the immutable artifact graph, its four kinds, the canonical JSON
  profile, three-axis freshness and the materialization commands; shared payload
  fixtures in `fixtures/artifact-payloads/`.
- [boards.md](contracts/boards.md) — the editable board graph, `current`/`pinned` item bindings and the
  narrative citation pins that only an explicit rebind moves.
- [screening-import.md](contracts/screening-import.md) — the two declared screening modes, the plate CSV, preview retention,
  all-or-nothing commit and the fenced publication.
- [report-publication.md](contracts/report-publication.md) — immutable document-board editions, the shared frozen
  publication manifest, the human publish command and the Reports reads.
- [report-export.md](contracts/report-export.md) — immutable HTML/PDF output, publication preconditions and contained workers.
- [delegated-credentials.md](contracts/delegated-credentials.md) — human-issued expiring credentials, scope ceilings and revocation.
- [ingestion-worker.md](contracts/ingestion-worker.md) — ingestion lease, retry, replay, asynchronous upload.
- [workspace-ownership.md](contracts/workspace-ownership.md) — workspace ownership and authorisation boundary.
- [workspace-writer-inventory.md](contracts/workspace-writer-inventory.md) — per-writer workspace duties for every database writer.
- `workspace-route-permissions.json`, `workspace-read-scopes.json` — the route
  classification a contract test checks against the OpenAPI schema.
- [local-mcp.md](contracts/local-mcp.md) — the local stdio MCP adapter: pinned SDK and protocol, the eight
  tools, refusal shape and lost-response recovery; `mcp/` holds its generated
  `tools.json` and `agent-guide.md` (`make mcp-guide`).

## `ops/`

- [audit-partitions.md](ops/audit-partitions.md) — how audit rows are partitioned and
  why they land in the default partition.
- [deploy-production.md](ops/deploy-production.md) — topology, host prep, image publishing,
  deploys, TLS, rollback, backups, cost checks and corpus loading.
- [ingestion-worker-liveness.md](ops/ingestion-worker-liveness.md) — read-only worker
  diagnostics, cancellation design and the audit-contention experiment.
- [pilot-catalogue.md](ops/pilot-catalogue.md) — explicit catalogue snapshots and reviewed pilot units.
- [response-runtime.md](ops/response-runtime.md) — Linux response supervision and containment.
- [retained-storage.md](ops/retained-storage.md) — measured volume capacity, reviewed
  workspace allowances and coherent backup/restore.
- [scientific-data-rollout-20260905.md](ops/scientific-data-rollout-20260905.md) — dated
  canonical-unit rehearsal and adoption procedure for upgrades crossing that boundary.
- [scientific-readiness.md](ops/scientific-readiness.md) — historical inventory,
  reviewed containment/admission and queued repair.
- [scientific-workbench-rollout.md](ops/scientific-workbench-rollout.md) — current storage
  topology, drained maintenance, activation evidence and recovery requirements.
- [workbench-capabilities.md](ops/workbench-capabilities.md) — the six default-off
  capability flags and live session discovery.

## `history/`

[Historical operations journal](history/README.md) — dated workbench release and
replacement plans, measurements and status ledgers. These are not current deployment
instructions or evidence that a later release passed its gates.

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
