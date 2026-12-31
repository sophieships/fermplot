# fermPlot architecture

How fermPlot's backend, worker, PostgreSQL database, and browser client connect. Domain
terms are defined in [`GLOSSARY.md`](../GLOSSARY.md); published scientific and
statistical methods live in [`docs/scientific-methods.md`](scientific-methods.md) and
[`docs/statistical-methods.md`](statistical-methods.md).
Machine-checked route, scope, field-ownership, OpenAPI, and MCP tool manifests live under
`docs/contracts/`.

## Workspace boundary

One deployment serves one organization whose teams operate in separate **workspaces**.
Private product data (runs, experiments, files, observations, artifacts, boards, reports,
receipts, jobs) belongs to one workspace. Platform reference data (metrics, units,
organisms, species, roles, settings, analysis conventions, user accounts) is global.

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
- Unknown or inaccessible workspaces and objects return generic `404`; insufficient
  workspace roles return `403 workspace_permission_denied`.
- PostgreSQL composite `(id, workspace_id)` foreign keys and deferrable constraint
  triggers enforce same-workspace lineage across direct and inherited tables.
- **No row-level security:** fermPlot does not use PostgreSQL RLS or per-organization
  catalogs and settings. Isolating untrusted organizations requires separate deployments
  and databases per customer. Keeping `workspace_id` on directly owned tables preserves
  a future shared-database path without paying that complexity cost today.
- Every exposed OpenAPI operation is classified in
  `docs/contracts/workspace-route-permissions.json` and
  `docs/contracts/workspace-read-scopes/`.

See the [seed train decision](seed-train.md) for inoculation links between runs.

## Run and experiment notes

Workspace viewers can read discussions. Technicians and higher roles can post notes and
reply. Authors and workspace admins can edit or delete them. An edit must include the
loaded `edited_at` value, initially null. A stale edit returns `409 note_changed` so the
writer can compare their draft with the current text. Deletion clears the text and
pin while retaining the thread identity for replies. Audit entries identify the note and
its subject without copying the text.

Experiment pins also appear on the selected run. Time pins move when the origin changes
only if a measurement channel has timestamps. Without an origin, a single source-relative
clock can carry time pins. With several independent clocks, the picker offers reading
pins instead. Reading pins follow the source cell at its current hour and
disappear from the plot when it is absent. Removing the source clears the source ID and
keeps the note, column and row. Notes leave quality flags and data revisions unchanged.
Run and experiment searches match the discussions on their respective pages. Run bundles
include notes in `run.json` with metadata. Full workspace bundles include `notes.jsonl`
when notes exist.
Delegated credentials cannot access or search discussions.

## Reusing a run setup

The upload handler and `POST /api/runs` start the same draft. A setup preview projects only
named planning fields, the organism and strain, equipment, operation mode, time zone, metric
and unit labels, planned design factors, and recipes. Drafts have fresh recipe identities,
including for nested stocks. Declared volume and gas sources, calibrations, opening amounts,
solution lots and bottle changes stay with the original run. Drafts start without readings,
recorded additions, events, samples, notes, files, results or dates. Feed plans and metric
labels are for planning only and supply no measurement or unit evidence.

Scientists can save, edit and delete named workspace templates. A preview digest covers the
source revision and settings. Starting up to 24 drafts checks that digest and writes the batch
in one command. Default names continue after the highest numbered run with that prefix in the
workspace. A name conflict rejects the whole batch. The receipt identifies the first draft
and lists the new run IDs in order.
Each run keeps its own settings and the originating template ID, name and revision. Editing or
deleting a template leaves those copies intact. Uploading from a draft attaches the file to
that run.

A follow-up batch selects one experiment revision and a source setup, vessel and planned
unit per draft. Empty settings are available when starting from a design. The command locks
the experiment and checks every source digest before binding drafts to free units or creating
treatment copies. A copy keeps the block and note. It gets a new label, position and reviewed
planned values. Changing any planned value clears the replicate group, replicate kind and
design role. A validation role never transfers to a copy. Placement, execution history and
prediction commitments stay on the original unit. The first assignment starts a planned
experiment. A refusal rolls back drafts, assignments, planned values and activation together.
Ordinary drafts start unassigned.

The planner shows copied and planned values together. It uses the plan for matching
temperature (Celsius), agitation (rpm), pH, strain, medium and feed settings. When a temperature
or agitation unit matches but the name is unfamiliar, the scientist chooses whether to
apply that factor to the setpoint. A changed medium leaves out the source medium recipe
and mixtures that use it. The planner identifies the recipe by the source medium name,
that name followed by “medium”, or “Medium”. Vessel changes do not scale settings.
Assigned experiment factors govern analysis. Sampling times are free text for the vessel
sheet and do not create observations. Browser printing reads the run, its
current assignment, planned factors and direct seed links. The QR code encodes the same
address printed on the sheet.

## Reads, data revisions, and snapshots

Each run carries a monotonic integer `data_revision` incremented once per committed
command that alters scientific or plot inputs. Scientific reads
(`GET /api/runs/{id}/data`, comparison, typed scientific queries) open a repeatable-read,
read-only PostgreSQL snapshot returning points, companions, and revisions coherently.
Browser query keys include `data_revision` so cache invalidation never serves stale series
data across writes.

## Command runners, receipts, and audit trail

Workspace mutations execute through `run_scoped_command`
(`backend/app/api/command_routes.py`), and platform or credential writes execute through
`run_global_command` (`backend/app/services/global_commands.py`).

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

- **Idempotent retries:** a committed workspace command stores one receipt keyed by
  `(workspace, principal, operation, idempotency_key)`. Matching retries replay the
  receipt (`Command-Replayed: true`); reusing a key for a different canonical request
  returns `409 idempotency_key_mismatch`.
- **Single committer:** handlers stage rows and audit entries without committing.
  `make lint-session-commits` enforces `backend/session-commit-allowlist.txt` for commits
  outside the runners.

### Audit trail

Commands stage append-only `audit_logs` rows with their changes (with a mandatory
closed-vocabulary `change_reason` plus optional `change_reason_note` required when
`change_reason` is `other` on governed existing-record run, curation, reprocessing,
experiment, plan, and response mutations; initial creations remain exempt); an accepted
command that changes nothing adds no entry, while refused system commands and pre-workspace
refusals record refusal entries. The
application database role holds `INSERT` and `SELECT` privileges on `audit_logs` and its
partitions, with no `UPDATE` or `DELETE`.

A workspace `files:stage` credential is exclusive and capped at technician. It admits
only `POST /api/source-files`. A per-credential limit runs before body parsing and audit,
including malformed uploads and denied routes. Every use within the budget records
a separate credential audit entry before body parsing, including denied operations and
retries. The staging command checks live authority under a credential share lock before
committing the file and its creation audit. Reading, promoting and deleting require
separate human authority.

Audit entries use no in-database hash chain. Chain-head locking serialized concurrent
writes (up to ~47 s audit INSERT durations under four writers) without stopping a
database-privileged actor from recomputing hashes. Tamper evidence against database
administrators requires signed copies outside the database.

## Ingestion layers, channel rows, and curation

```mermaid
flowchart LR
  file[time-series file] --> mem["parse, normalize, validate (in memory)"]
  mem -->|valid metric + unit| chunks[measurement_channels]
  chunks --> reads["plots, exports, and scientific responses"]
```

- Time-series ingestion parses, normalizes, and validates readings in memory, then writes
  chunked curated `measurement_channels` rows (~100,000 points per chunk) directly while
  retaining the original uploaded source file. Readings with unresolved or incompatible
  units produce no curated channel rows and are reported in ingestion diagnostics.
- **Run origin:** `runs.origin_ts_utc` is the instant elapsed hours count from. A person
  declares it, or a successful ingestion derives it from the earliest timestamp in its
  file; a derived origin never replaces a declared one. The first derived origin gives
  hours to samples stored with only a timestamp. It is refused with
  `run_origin_hours_disagree` when a sample's supplied hours differ from the hours of its
  timestamp by more than `SUPPLIED_HOURS_TOLERANCE` (0.001 h). The refusal names each
  sample's kind, id, supplied hours and derived hours, and leaves the run and its samples
  unchanged until a person corrects the samples or declares the origin.
- **Why PostgreSQL channel rows:** channel rows stay inside PostgreSQL rather than
  external Parquet files so transactions, backups, and workspace foreign keys cover them.
  Reads select channel chunks by run and time window rather than cross-run time ranges
  where TimescaleDB optimizes. Plot reduction runs in Python rather than unnesting full
  series inside PostgreSQL.
- Each source channel maps to one **acquisition** by default; the synthetic corpus loader
  uses the same ingestion path as interactive uploads.
- **Current generation only:** tables hold only the current generation rather than keeping
  older generations (which would force every reader to filter by generation) or
  event-sourcing bulk loads (which would slow reads and bypass direct DB constraints).
  Reprocessing atomically commits a new generation, replays eligible curations in
  `(created_at, id)` order, writes an immutable `channel_jsonl_gz_v1` columnar snapshot
  of the superseded `measurement_channels` under
  `UPLOAD_STORAGE_DIR/superseded_generations/<workspace_id>/<job_id>.jsonl.gz` (recording
  its SHA-256 and metadata on `ingestion_jobs` and cleaning up on transaction rollback;
  assay-source reprocessing replaces assay rows without writing a channel snapshot),
  deletes the prior generation, and marks prior terminal jobs `superseded`.
  `GET /api/workspace-export` carries the lightweight lineage ledger by default
  (`include_superseded_snapshots=true` bundles verified snapshots), and workspace admins
  download individual snapshots at `GET /api/runs/{run_id}/superseded-snapshots/{job_id}`.
- **Delegated `export:read` scope:** off by default and mintable only by workspace admins
  while staying within the `scientist` role ceiling (`viewer` / `technician` / `scientist`,
  never `admin`); demoting the issuing admin immediately closes live `export:read` access.
  It opens `GET /api/runs/{run_id}/export` (enforcing fixed-run allow-lists when
  `resource_mode == "runs"`, omitting split/shared source files and multi-run curation
  actions that span unlisted runs, and excluding `audit.jsonl`) and
  `GET /api/workspace-export` (in `workspace` mode only, returning a `scientific`-scoped
  Workspace Bundle without `audit.jsonl`, superseded snapshots, or membership/email PII,
  while retaining scientific record attribution display names;
  `include_superseded_snapshots=true` and
  `GET /api/runs/{run_id}/superseded-snapshots/{job_id}` remain refused). Every export logs
  an `AuditAction.EXPORT` row recording both the owning human principal and, when delegated,
  the delegated credential ID and fingerprint.
- **Taking out an import.** Preview locks the run then the source and rolls back.
  Confirmation repeats the checks, records the reason and advances the revision.
  Removed rows stay outside live tables until restored with their IDs and overrides.
  Uploads and jobs remain in history. A withdrawn file can be uploaded again.
  Direct and folder uploads follow moves and replacements to the live source.
  Other imports or results keep a sample live. Each import records its fields so
  removal preserves shared fields and corrections. Reprocess legacy assays first.
  Without a derived zero, timestamped samples recover supplied hours. A returning
  zero reprojects sample and phase hours. A first import checks supplied hours.
  Pins and seed links stay with the run. Event files group all sheets by run and
  filename, retaining row evidence. Linked events block removal.
- **Point overrides:** scientist point curations write `measurement_point_overrides`
  addressed by source cell `(data_source_id, column_name, row_index)` and apply at read
  time without mutating channel rows, preserving ingestion provenance across reprocessing.

## Declared state machines and background jobs

Five core status machines (`RUN_STATUS`, `INGESTION_JOB`, `UPLOADED_FILE`,
`EXPERIMENT_STATUS`, `JOB`) are declared in `backend/app/core/*_status.py` and enforced
by PostgreSQL triggers so invalid transitions fail for every writer.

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

Background work (ingestion, response evaluation, response previews, async artifact
materialization, staged file review, and source-profile matching) runs in the worker process from the shared
`jobs` table (`docs/ops/stuck-states.md` covers recovery):

- **Slots and backends:** per-workspace concurrency slot pools bound parallelism without
  starving other workspaces; a job holds its slot until both execution and its registered
  PostgreSQL backend finish (a stopped heartbeat does not prove database work ended).
- **Confined system identity:** automated response refreshes after catalog/version updates
  run under an internal system identity restricted by database constraints to that single
  operation, with no API key or workspace membership. This avoids attributing automated
  refreshes to a person, breaking when a user leaves, or granting a service principal
  workspace-wide roles.

## Scientific evaluation and balance packages

- **Analysis choices:** `backend/app/core/analysis_choices.py` holds the single code
  register of guarantees, defaults, and declarations served at `GET /api/analysis-choices`.
- **Balance packages:** `app.services.balance` separates `retained` (resolution and
  preparation), `evaluator` (methods and projection), `run_facts` (declarations and
  reactor-record assembly), and `kernel` (pure unsteady-state balance, closure, and gas
  math), enforced by import-linter contracts.
- **Saved treatment comparisons:** `treatment_comparison:v1` runs the live comparison service
  (`app.services.run_comparison`) and saves its result only when the fingerprint, run
  revisions, catalog and requested times equal those the reader reviewed. Create, new
  version, refresh and a worker attempt all make this check, so an outdated review is
  reopened in Compare, never silently recomputed. The manifest also keeps the active plan's
  decision for each metric with a channel that reported no unit. A plan that decides one of
  them otherwise makes the comparison stale (`plan_changed`), and publication locks the plan
  while it checks.
- **Methods and citations:** [`docs/scientific-methods.md`](scientific-methods.md) and
  [`docs/statistical-methods.md`](statistical-methods.md).

## Frontend client

The frontend (`frontend/`) is a static React 19 single-page application built with Vite
and served by nginx (routing `/api` to FastAPI and fallback paths to `index.html`). All
workspace data is fetched client-side through TanStack Query with per-resource revisioned
key factories, generated OpenAPI response types, and shared receipt/idempotency hooks
([`frontend/README.md`](../frontend/README.md)).

### Comparing daily exports

A scientist can check a newer time-series file against an existing source. Matching
requires the same interpretation, columns, metrics and units. The comparison uses each
column's original instant or elapsed hour and its reported value before curation.
Repeated times in one column cannot be paired unambiguously. The review counts
additions, omissions and changes, and shows old and new values for the first 200 changes. Confirmation either
keeps both acquisitions or withdraws the earlier generation and reapplies point edits,
quality marks and deviation notes only to unchanged readings. Kept column mappings
follow the interpretation. A declared clock alignment stays with the old source.
Restoring a replaced file withdraws its replacement in the same command.

Moving a file locks both runs in ID order, imports the original bytes with the stored
interpretation into the destination and withdraws the original generation. Both run
revisions change together. The original source keeps its run-specific curation.
Restoring it reverses the move across both runs.

Reading a source again with a different approved profile or time zone reuses the
retained upload. Its new interpretation has a separate identity. The old generation
and its corrections stay recoverable. For a small file, a failed read rolls the change back.
A time zone change includes other assay files connected through shared samples, so
the affected files can be read and restored together.

For a large file the review warns that confirmation withdraws the original and
queues a normal ingestion job in the same transaction. Growing exports are estimated
at the earlier file's readings per byte. Kept mappings follow the same layout.
Corrections, exclusions, notes, pins and alignment stay with the earlier source.
After the worker finishes or fails the scientist can restore the previous generation.
The interim revision has no readings from either version.
