# fermPlot architecture in plain words

This document says how the parts of fermPlot connect, in words a reader new to the code
can follow. Each part links to the contract that holds its rule and to the ADR that holds
the reason. `docs/README.md` says which document holds which type of fact. When this
document and a contract disagree, the contract is right and this document needs fixing.

## The two questions

Run data readers and workspace commands answer two questions.

- **Which version of this data did I read?** The answer is the **data revision** of the
  run.
- **Did the server accept my command?** A **receipt** records the accepted workspace
  command and lets the server recognize a retry.

## The words

Read `GLOSSARY.md` for terms such as run, observation, acquisition, and audit trail.
The terms below describe the architecture and appear in the ADRs.

- **Principal.** An authenticated user or the system service principal that recomputes
  responses. The local MCP adapter acts as the user who issued its delegated credential.
  A workspace membership gives a user one **role**: viewer, technician, scientist or admin.
- **Platform.** The part of the system no workspace owns: metrics, units, organisms,
  roles, settings and user accounts. Platform data is global to the deployment.
- **Deployment.** One running copy of fermPlot with its own database. A deployment serves
  one organization, and its workspaces are that organization's teams.
- **Layers.** Time-series ingestion writes raw and normalized rows. A reading with an
  incompatible unit has no curated row. The glossary distinguishes
  [readings from assay results](../GLOSSARY.md#what-is-measured).
- **Segment.** The part of one source that feeds one acquisition, such as one parser
  column of a time-series file.
- **Idempotency key.** A random string the client makes once per intended change and sends
  again, unchanged, on every retry of that change.
- **Command.** One requested change to data. Its **operation** is the name of its kind,
  such as `run.archive`.
- **Receipt.** The stored record of one accepted workspace command. It names the result
  and, where one applies, the data revision that the command left.
- **Handler.** The function that does the domain work of one command.
- **Runner.** The function that applies shared checks and commits the work of a
  handler. There are three runners: one for workspace commands, one for platform
  commands and one for credential commands such as sign-in and password reset.
- **Capability.** A switch for the whole deployment that turns a group of operations
  off. An **ungated** operation is one that no capability can turn off.
- **Advisory lock.** A PostgreSQL lock on a number that the application selects. The
  lock stays until the transaction ends. Two transactions that ask for the same number
  run one after the other.
- **Corpus loader.** The script that loads synthetic runs in bulk (`db/corpus/loader.py`).

## The workspace is the boundary

Each row of private product data belongs to one workspace. Product routes require
an active membership, and a principal has one role in the selected workspace.
Platform admins can read workspace audit entries through the global audit endpoint.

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

A reader can check the code against these statements:

- **Direct and inherited owners.** Runs and other directly owned product rows require
  a workspace ID. The audit table uses a null workspace ID for platform entries.
  Events and samples inherit the run's workspace. Some child rows also store the ID,
  such as acquisition source segments.
- **One selector.** The request header `X-Workspace-ID` is the only value that selects
  the workspace. A request body never names an owner.
- **Scoped lookups.** The server returns a generic `404` when a workspace or target lookup
  finds nothing visible to the principal. A route can refuse an insufficient workspace
  role with `403 workspace_permission_denied` before it looks up the target.
- **Same-workspace links.** Composite foreign keys and triggers enforce workspace
  lineage. Application code can check it again to give a clearer message.
- **A membership can change during a request.** The runner reads the membership and the
  role again inside the write transaction. Thus a principal who lost access cannot
  complete a write that the server admitted a moment before.
- **A run reads platform data by id.** A run names a metric by its id. fermPlot does not
  copy the definition of the metric into the workspace.

The workspaces are teams of one organization. These protections are not sufficient for
customers who do not trust each other. A hosted service gives each customer its own
database.

Rule: `docs/contracts/workspace-ownership.md`. Reason: ADR-0011.

## Reads: the data revision

Each run has a data revision. A client that holds a data revision can tell if its copy
of the data is old.

The browser includes the data revision in the cache keys for run readings and events.
A mutation, a cross-tab message or a revision mismatch can install a newer revision.
That path removes older reading entries. A conditional detail read can advance the
revision and leave older entries in the cache under their original keys.

Rule: `docs/contracts/run-data.md`, "Revision-addressed cache". Reason: ADR-0001.

## Writes: the receipt

Each workspace receipt has an idempotency key. The server keeps one receipt for each
combination of workspace, principal, operation and key.

```mermaid
sequenceDiagram
  participant C as Client
  participant S as Server
  C->>S: PATCH run, key K, body B
  S->>S: no receipt for K: run handler, store receipt
  S--xC: 200, receipt, revision 7 (lost on the network)
  C->>S: PATCH run, key K, body B (retry)
  S->>S: check access and match the canonical request
  S-->>C: 200, same receipt, header Command-Replayed: true
  C->>S: PATCH run, key K, body B2
  S-->>C: 409 idempotency_key_mismatch
```

- A retry returns the stored receipt when the scoped key and canonical request match
  and the live access and capability checks pass. The server skips the handler and
  commits no change.
- The server compares the path, precondition and validated body. Reusing a scoped
  key for a different canonical request returns `409 idempotency_key_mismatch`.
- The command conventions say
  [when the client must supply a key](contracts/conventions.md#idempotency-keys-2026-11-22).
- A refusal leaves no committed receipt or domain change from the command transaction.

Rule: `docs/agents/write-path.md`. Reason: ADR-0001 and ADR-0002.

## The workspace command runner

The route gives the runner a handler and the command details. The runner checks access
and commits the handler's work and the receipt together. A prepared command can check
for replay and prepare its inputs before this write transaction.

```mermaid
sequenceDiagram
  participant B as Browser hook
  participant R as Route
  participant X as Runner
  participant H as Handler
  participant D as PostgreSQL
  B->>R: request with workspace context and a client key if supplied
  R->>X: run_scoped_command(operation, key, handler)
  X->>D: advisory lock on (workspace, principal, operation, key)
  X->>D: re-read membership and role
  X->>D: is the target visible to this principal
  X->>X: is the capability on, unless the operation is ungated
  X->>D: is there a committed receipt for this key
  alt receipt exists and canonical request and credential pass
    X-->>R: stored receipt, Command-Replayed: true
    R-->>B: stored receipt
  else no receipt
    X->>H: handler(context)
    H->>D: stage changes and any audit entries
    H-->>X: result and revision
    X->>D: insert receipt, commit
    X-->>R: receipt
    R-->>B: receipt
  end
```

The purpose of each step:

- **The advisory lock.** Attempts with the same scoped key take turns. A retry can
  replay a committed receipt. If the previous attempt rolled back, the handler can run.
- **The membership read.** The principal must have access when the write commits, and
  not only when the request arrives.
- **The visibility check.** It keeps the `404` rule inside the lock.
- **The capability check.** It refuses an operation that a capability turned off. One
  place in the code lists the ungated operations.
- **The receipt lookup.** It is the retry behavior that the section above describes.
- **The handler.** A run edit locks the existing run, so edits to that run take turns.
  A create handler can insert a new row. A run edit that changes nothing returns
  a receipt without an audit entry.
- **The commit.** Within a command, the runner owns the commit.

`make lint-session-commits` scans transaction commits in `backend/app`. Calls it
counts outside the runners must match `backend/session-commit-allowlist.txt`.
The list covers worker, loader and maintenance transactions as well as some routes.

Rule: `docs/agents/write-path.md` and `docs/contracts/workspace-writer-inventory.md`.
Reason: ADR-0002.

## Platform commands and credential commands have their own runners

See [platform and credential writes](agents/write-path.md#platform-and-credential-writes).

## A reading has three layers

```mermaid
flowchart LR
  file[time-series file] --> raw[raw] --> norm[normalized]
  norm -->|if eligible| cur[curated]
  cur --> chunks[channel rows]
  chunks --> reads["time-series plots, exports and response inputs"]
```

fermPlot stores a time-series channel in one or more channel rows, one per chunk.
Readers use these rows with metric and unit records and point overrides. The run
bundle also reads assay results and their sample, metric and unit information.
A reading that has no number has a value condition that gives the reason.

Rule: `docs/contracts/measurement-rw.md` and `docs/contracts/run-data.md`.
Reason: ADR-0004.

## A change replaces data and adds an audit entry

The observation tables hold the current generation of each source. A successful
reprocess writes a new generation and deletes the older generation's observations in
one transaction. It also marks eligible older jobs `superseded`.

```mermaid
flowchart LR
  src[source] --> g1[generation 1: rows deleted, job superseded]
  src --> g2[generation 2: current rows]
  g2 --> reader[readers]
  g1 -. job status change .-> ledger[audit trail]
```

A curation does not change the reading that ingestion made. fermPlot stores a quality
mark or a changed number as an override of one reading. It applies the override when it
reads the channel. A time-series reprocess replays applied corrections of eligible
types for that source. When an eligible correction cannot apply, fermPlot records
the reason.

Commands that change data add audit entries with snapshots for the operation. A
snapshot over the size limit holds a preview and its original length. The database
account of the application cannot change or delete an entry. Audit lists and the
run bundle for workspace admins read these entries.

Rule: `docs/contracts/ingestion-worker.md` and `docs/contracts/measurement-rw.md`.
Reason: ADR-0005 and ADR-0009.

## A run status changes only along declared moves

```mermaid
stateDiagram-v2
  [*] --> draft: run created
  draft --> completed: curated generation commits
  completed --> draft: empty ingestion leaves no curated data
  draft --> archived: DELETE /api/runs/id
  running --> archived: DELETE /api/runs/id
  completed --> archived: DELETE /api/runs/id
  archived --> draft: PATCH status
  archived --> completed: PATCH status, with a channel or assay result
```

The diagram shows all the moves. The request `DELETE /api/runs/{id}` archives the run
without deleting it. A `PATCH` of the status restores an archived run.

`RUN_STATUS` in `core/run_status.py` declares the moves. A trigger on `runs` refuses any
other move. Each writer changes the status only if the status is still the one that it
read. Each move adds an entry to the audit trail with the status before and after.

Rule: `docs/contracts/state-machine-inventory.md`. Reason: ADR-0006 and ADR-0010.

## An ingestion job and its uploaded file change only along declared moves

An ingestion job and its uploaded file have separate status moves. `INGESTION_JOB` and
`UPLOADED_FILE` in `core/ingestion_status.py` list them. A trigger on each table refuses
other moves. An authorized operator can queue an eligible failed job again. The retry
returns a failed upload to `processing` and leaves a completed upload completed.

Rule: `docs/contracts/ingestion-worker.md`. Reason: ADR-0010.

## An experiment status changes only through its actions

`EXPERIMENT_ACTIONS` in `core/experiment_status.py` lists the moves that each action
makes. A binding, or a move of a run into a `planned` experiment, makes the `start` move.
A trigger on `experiments` refuses any other move.

Rule: `docs/contracts/study-planning.md`. Reason: ADR-0010.

## Analysis choices

The analysis choice register sits in backend core. The read API exposes the register
through closed response models. Scientific services apply the choices where they
calculate results or prepare reads. See the [analysis choices contract](contracts/analysis-choices.md)
and [ADR-0013](adr/0013-one-register-for-analysis-choices.md).

## Balance packages

The `app.services.balance.retained` package resolves and prepares balance
responses. The `evaluator` applies scientific methods and projects their results.
The `run_facts` package reads declarations and builds reactor records that the
`kernel` computes on. Each layer exposes its package as its public module.
Import contracts enforce that boundary and the order of dependencies.

## A job changes only along declared moves

A job is `queued`, `running`, `succeeded`, `failed` or `cancelled`. The last three are
final. `JOB` in `core/job_status.py` lists the moves, and a trigger refuses any other
move. A response job and the job that makes a saved output each link to a subject row.
Triggers protect the subject's identity and tie its result to job success.
A failed response job has a code from
`ResponseFailureCode`.

Rule: `docs/contracts/jobs.md` and `docs/contracts/scientific-response-jobs.md`.
Reason: ADR-0010.

## Each waiting state has an owner

Sessions and delegated credentials have no table of moves. Each has one SQL condition on
the database clock that all readers use (`session_live`, `delegated_credential_live`).

A job can keep its slot after its code returns, until fermPlot confirms that its
database backend is gone. A response job tries to abandon unpublished storage on
its way out. The storage reconciler can recover a reservation if that cleanup fails.

`make stuck-states` lists the rows of each machine in `db/stuck_states.py` that are past
their deadline or that have no owner. It uses one read-only transaction.

Rule: `docs/ops/stuck-states.md` and `docs/contracts/jobs.md`. Reason: ADR-0010.

## A loader uses the product writers

The corpus loader uses the time-series and assay ingestion paths for observations.
It moves the run to `completed` through the same status writer as an upload.
The database requires an assay acquisition for an assay result with lineage, with
an exception for projections that keep the source reading's lineage.

Rule: `docs/contracts/ingestion-worker.md`. Reason: ADR-0007.

## The frontend is a set of static files

nginx in the frontend container serves the built app and sends every path that is not a
file to `index.html`. The router runs in the browser. The front nginx sends `/api` to the
backend. The browser asks the backend for the auth mode when the app starts, and asks who
is signed in before it shows a private page. There is no frontend server.

Reason: ADR-0012.

## The frontend reads on the client with one key factory

The browser uses the shared HTTP client for workspace API requests. It sends session
refresh directly to the auth endpoint. TanStack Query reads can use generated OpenAPI
response types or validate responses with a runtime schema. Each resource's key factory
builds its revisioned keys.

The shared receipt hook keeps an idempotency key while the outcome is unknown and
invalidates the cache entries its caller names after an answer. Experiment authoring
handles its own retry. Batch ingestion updates its cached result directly without a
batch-level key. The page frame is a static file and holds no workspace.

Rule: `frontend/README.md`, "Reads and writes". Reason: ADR-0008.
