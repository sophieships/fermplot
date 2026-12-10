# fermPlot architecture

How fermPlot's backend, worker, PostgreSQL database, and browser client connect. Domain terms are defined in [`GLOSSARY.md`](../GLOSSARY.md); detailed specifications live in [`docs/contracts/`](contracts/) and costly-to-reverse trade-offs in [`docs/adr/`](adr/).

## Workspace boundary

One deployment serves one organization whose teams operate in separate **workspaces**. Private product data (runs, experiments, files, observations, artifacts, boards, reports, receipts, jobs) belongs to one workspace. Platform reference data (metrics, units, organisms, species, roles, settings, analysis conventions, user accounts) is global.

```mermaid
flowchart LR
  subgraph platform [Platform, global]
    metrics["metrics, units, organisms, species"]
    roles[roles]
    settings[settings]
    users[user accounts]
  end
  subgraph wsA [Workspace A]
    runA[runs, experiments, files, observations, receipts, audit entries]
  end
  subgraph wsB [Workspace B]
    runB[runs, experiments, files, observations, receipts, audit entries]
  end
  runA -. reads by id .-> metrics
  runB -. reads by id .-> metrics
  wsA x--x|no references| wsB
```

- `X-Workspace-ID` is the sole workspace selector; request bodies never choose an owner.
- Unknown or inaccessible workspaces and objects return generic `404`; insufficient workspace roles return `403 workspace_permission_denied`.
- PostgreSQL composite `(id, workspace_id)` foreign keys and deferrable constraint triggers enforce same-workspace lineage across direct and inherited tables.
- fermPlot does not use PostgreSQL row-level security; isolating untrusted organizations requires separate deployments and databases.

Rule: [`docs/contracts/workspace-ownership.md`](contracts/workspace-ownership.md). Reason: [ADR-0011](adr/0011-one-organization-per-deployment.md).

## Reads, data revisions, and snapshots

Each run carries a monotonic integer `data_revision` incremented once per committed command that alters scientific or plot inputs. Scientific reads (`GET /api/runs/{id}/data`, comparison, typed scientific queries) open a repeatable-read, read-only PostgreSQL snapshot returning points, companions, and revisions coherently. Browser query keys include `data_revision` so cache invalidation never serves stale series data across writes.

Rule: [`docs/contracts/run-data.md`](contracts/run-data.md). Reason: [ADR-0001](adr/0001-data-revision-and-receipt.md).

## Command runners, receipts, and audit trail

Workspace mutations execute through `run_scoped_command` (`backend/app/api/command_routes.py`), and platform or credential writes execute through `run_global_command` (`backend/app/services/global_commands.py`).

```mermaid
sequenceDiagram
  participant B as Browser hook
  participant R as Route
  participant X as Runner
  participant H as Handler
  participant D as PostgreSQL
  B->>R: request with workspace context and Idempotency-Key
  R->>X: run_scoped_command(operation, key, handler)
  X->>D: advisory lock on (workspace, principal, operation, key)
  X->>D: check visibility, capability, and committed receipt
  alt receipt exists and canonical request matches
    X-->>R: stored receipt, Command-Replayed: true
  else no receipt
    X->>H: handler(context) stages rows and audit entries
    H-->>X: result and revision
    X->>D: insert receipt and commit
    X-->>R: receipt
  end
```

- **Idempotent retries:** a committed workspace command stores one receipt keyed by `(workspace, principal, operation, idempotency_key)`. Matching retries replay the receipt (`Command-Replayed: true`); reusing a key for a different canonical request returns `409 idempotency_key_mismatch`.
- **Single committer:** handlers stage rows and audit entries without committing. `make lint-session-commits` enforces `backend/session-commit-allowlist.txt` for commits outside the runners.
- **Append-only audit trail:** the application database role has `INSERT` and `SELECT` privileges on `audit_logs`, with no `UPDATE` or `DELETE`.

Rule: [`docs/agents/write-path.md`](agents/write-path.md) and [`docs/contracts/conventions.md`](contracts/conventions.md). Reason: [ADR-0001](adr/0001-data-revision-and-receipt.md), [ADR-0002](adr/0002-one-command-runner-for-workspace-writes.md), and [ADR-0009](adr/0009-the-audit-trail.md).

## Ingestion layers, channel rows, and curation

```mermaid
flowchart LR
  file[time-series file] --> raw[raw] --> norm[normalized]
  norm -->|valid metric + unit| cur[curated]
  cur --> chunks[measurement_channels]
  chunks --> reads["plots, exports, and scientific responses"]
```

- Time-series ingestion writes raw, normalized, and chunked curated `measurement_channels` rows (~100,000 points per chunk). Readings with unresolved or incompatible units stay in normalization as `suspect` and produce no curated rows.
- Each source channel maps to one **acquisition** by default; the synthetic corpus loader uses the same ingestion path as interactive uploads.
- Reprocessing atomically commits a new generation, replays eligible curations in `(created_at, id)` order, deletes the prior generation, and marks prior terminal jobs `superseded`.
- Scientist point curations write `measurement_point_overrides` addressed by source cell `(data_source_id, column_name, row_index)` and apply at read time without mutating channel rows.

Rule: [`docs/contracts/source-interpretation.md`](contracts/source-interpretation.md) and [`docs/contracts/measurement-rw.md`](contracts/measurement-rw.md). Reason: [ADR-0004](adr/0004-channel-rows.md), [ADR-0005](adr/0005-a-reprocess-replaces-the-generation.md), and [ADR-0007](adr/0007-acquisitions-and-bulk-loads.md).

## Declared state machines and background jobs

Five core status machines (`RUN_STATUS`, `INGESTION_JOB`, `UPLOADED_FILE`, `EXPERIMENT_STATUS`, `JOB`) are declared in `backend/app/core/*_status.py` and enforced by PostgreSQL triggers so invalid transitions fail for every writer.

```mermaid
stateDiagram-v2
  [*] --> draft: run created
  draft --> completed: curated generation commits
  completed --> draft: empty ingestion leaves no curated data
  draft --> archived: DELETE /api/runs/id
  running --> archived: DELETE /api/runs/id
  completed --> archived: DELETE /api/runs/id
  archived --> draft: PATCH status
  archived --> completed: PATCH status, with channel or assay
```

Background work (ingestion, response evaluation, response previews, async artifact materialization, and source-profile matching) runs in the worker process from the shared `jobs` table. Workers use lease tokens, per-workspace concurrency slot pools, fixed SQL/wall deadlines, and a reaper thread (`make stuck-states` inspects overdue rows).

Rule: [`docs/contracts/scientific-response-jobs.md`](contracts/scientific-response-jobs.md) and [`docs/ops/stuck-states.md`](ops/stuck-states.md). Reason: [ADR-0006](adr/0006-run-lifecycle.md) and [ADR-0010](adr/0010-declared-status-moves.md).

## Scientific evaluation and balance packages

- **Analysis choices:** `backend/app/core/analysis_choices.py` holds the single code register of guarantees, defaults, and declarations served at `GET /api/analysis-choices`.
- **Balance packages:** `app.services.balance` separates `retained` (resolution and preparation), `evaluator` (methods and projection), `run_facts` (declarations and reactor-record assembly), and `kernel` (pure unsteady-state balance, closure, and gas math), enforced by import-linter contracts.
- **Specifications:** [`scientific-specifications.md`](contracts/scientific-specifications.md), [`reactor-balance.md`](contracts/reactor-balance.md), [`reactor-closure.md`](contracts/reactor-closure.md), [`reactor-gas.md`](contracts/reactor-gas.md), [`study-effects.md`](contracts/study-effects.md), and [`run-calibrations.md`](contracts/run-calibrations.md).

## Frontend client

The frontend (`frontend/`) is a static React 19 single-page application built with Vite and served by nginx (routing `/api` to FastAPI and fallback paths to `index.html`). All workspace data is fetched client-side through TanStack Query with per-resource revisioned key factories, generated OpenAPI response types, and shared receipt/idempotency hooks (`frontend/README.md`).
