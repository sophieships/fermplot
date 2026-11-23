# fermPlot architecture in plain words

This document says how fermPlot is meant to work, in words a reader new to the code can
follow. It describes the target the decisions in `docs/adr/` set. It holds no counts, no
dates of delivery and no statement about which part is finished; those live in the places
the last section names. When this document and an ADR disagree, the ADR is right and this
document needs fixing.

## The two questions

Every part of the system must answer two questions the same way.

- **Which version of this data did I read?** The answer is a **revision**: a counter the
  server keeps for each run, described below.
- **Did my write happen, exactly once?** The answer is a **receipt**: a stored record of
  one accepted write, described below.

Most of the rules below exist to make those two answers uniform.

## The words

`GLOSSARY.md` defines the words of the lab domain: run, observation, generation, source,
channel, acquisition, study, data revision, command, receipt, audit ledger. Read it first.
This list adds the words the architecture itself needs and the ADRs use.

- **Principal.** Whoever acts: a signed-in user, or a service principal that holds an API
  key. The local MCP adapter acts as the user who issued its delegated credential. A
  principal becomes a member of a workspace with one **role**: viewer, technician,
  scientist or admin.
- **Platform.** The part of the system no workspace owns: metrics, units, roles, settings
  and user accounts. Platform data is global to the deployment.
- **Deployment.** One running copy of fermPlot with its own database. A deployment serves
  one organisation, and its workspaces are that organisation's teams.
- **Layers.** An observation is stored three times: a **raw** row (what the file said), a
  **normalized** row (the resolved metric and unit, and why) and a **curated** row (what
  the scientist reads). The curated rows live in the `measurements` table.
- **Segment.** The part of one source that feeds one acquisition, such as one parser
  column of a time-series file.
- **Idempotency key.** A random string the client makes once per intended change and sends
  again, unchanged, on every retry of that change.
- **Operation.** The name of a kind of command, such as `run.archive`.
- **Handler.** The function that performs one command's domain work.
- **Runner.** The function that wraps every handler with the same checks and the same
  commit. There is one runner for workspace writes, one for platform writes and one for
  credential writes such as sign-in and password reset.
- **Capability.** A deployment-wide switch that turns a group of operations off. An
  **ungated** operation is one no capability can turn off.
- **Transaction fence.** The point where a background worker or the bulk loader commits
  one unit of work.
- **Advisory lock.** A PostgreSQL lock on a number the application chooses, held until the
  transaction ends. Two transactions that ask for the same number run one after the other.
- **Alpha.** The one running deployment. It holds synthetic data only. The counts in the
  ADRs' Context sections were read from it.
- **Corpus loader.** The script that bulk-loads synthetic runs (`db/corpus/loader.py`).
- **Run slice.** The first change built to the ADRs: the five run writers moved onto the
  workspace runner, merged in PR #1485.

## The workspace is the boundary

A workspace is the unit of ownership, visibility and permission. The mental model is a
locked room. Data lives in one room. A principal enters one room at a time, with one role.
Nothing in one room points at anything in another room.

```mermaid
flowchart LR
  subgraph platform [Platform, global]
    metrics[metrics and units]
    roles[roles]
    settings[settings]
    users[user accounts]
  end
  subgraph wsA [Workspace A]
    runA[runs, studies, files, observations, receipts, audit rows]
  end
  subgraph wsB [Workspace B]
    runB[runs, studies, files, observations, receipts, audit rows]
  end
  runA -. reads by id .-> metrics
  runB -. reads by id .-> metrics
  wsA x--x|no references| wsB
```

How the model is specified, so that a reader can check the code against it:

- **Ownership is a column on the owner.** A table a workspace owns directly (runs,
  studies, uploaded files, sources, curated observations) has a `workspace_id` column that
  is never null. A row that cannot name its workspace cannot be inserted. A child table
  (events, phases, raw and normalized rows, samples, assay results) has no workspace
  column; it belongs to its parent's workspace through a foreign key. Composite foreign
  keys and triggers check that linked rows share one workspace.
- **One selector.** The request header `X-Workspace-ID` is the only thing that chooses the
  workspace. A request body never names an owner.
- **Invisible means absent.** A workspace or object the principal cannot see answers a
  generic `404`. The server never reveals that the object exists. `403` is used only for an
  object the principal can see but may not change.
- **Lineage is enforced in the database.** A rule such as "an observation belongs to its
  run's workspace" is a foreign key, a CHECK constraint or a trigger. Application code may
  repeat the check to give a better message, but the database check is the one that counts.
- **Membership can change under a request.** The runner re-reads the principal's
  membership and role inside the write transaction, so a revoked member cannot complete a
  write that was admitted a moment earlier.
- **Platform data is read by id and never copied in.** A run names a metric by id. The
  metric's definition stays global and versioned.

The rooms are teams of one organisation. The protections above are not extended against
tenants who distrust each other: a hosted service runs one database per customer, and the
owner columns stay, so a shared database remains possible.

The full specification is `docs/contracts/workspace-ownership.md`.
Decision: ADR-0011.

## Reads: the revision

Each run carries `data_revision`. The counter moves only when a reader of the run's
observations would see something different: a new generation, a curation, an event or
phase edit, or a new time origin for the run. It does not move when `updated_at` or
another bookkeeping column changes.

A client that holds a revision can tell if its copy is stale. In the browser every cached
read of data the revision governs carries the revision in its cache key. When a newer
revision arrives, the entries keyed by the older revision are removed. No list of "what to
invalidate" has to be maintained, because the key itself names the version.

Two alternatives are rejected. A timestamp cannot tell two writes in the same second apart,
and it moves on writes that change nothing a reader sees. A hash of the content is exact
but costs a full read to compute on every check.

Decision: ADR-0001.

## Writes: the receipt

Every workspace receipt carries an idempotency key. The server keeps one receipt per
workspace, principal, operation and key. The sequence below shows what the key buys.

```mermaid
sequenceDiagram
  participant C as Client
  participant S as Server
  C->>S: PATCH run, key K, body B
  S->>S: no receipt for K: run handler, store receipt
  S--xC: 200, receipt, revision 7 (lost on the network)
  C->>S: PATCH run, key K, body B (retry)
  S->>S: receipt for K exists, body matches
  S-->>C: 200, same receipt, header Command-Replayed: true
  C->>S: PATCH run, key K, body B2
  S-->>C: 409 idempotency_key_mismatch
```

- A retry with the same key and the same body returns the stored receipt and does no work.
- The same key with a different body is refused. The client made two different changes
  under one key, which is a client bug the server must not guess around.
- A write that a retry could apply twice is refused without a key
  (`422 idempotency_key_required`); for other writes the server mints one.
- A refusal commits nothing and leaves no receipt. Only accepted writes have receipts.

Decision: ADR-0001 and ADR-0002.

## One runner for every workspace write

A handler does domain work only. The runner does everything else, in a fixed order, inside
one database transaction. The route binds the ids and the request body into the handler
before it hands the handler to the runner.

```mermaid
sequenceDiagram
  participant B as Browser hook
  participant R as Route
  participant X as Runner
  participant H as Handler
  participant D as PostgreSQL
  B->>R: request with X-Workspace-ID and Idempotency-Key
  R->>X: run_scoped_command(operation, key, handler)
  X->>D: advisory lock on (workspace, principal, operation, key)
  X->>D: re-read membership and role
  X->>D: is the target visible to this principal
  X->>X: is the capability on, unless the operation is ungated
  X->>D: is there a committed receipt for this key
  alt receipt exists
    X-->>R: stored receipt, Command-Replayed: true
    R-->>B: stored receipt
  else no receipt
    X->>H: handler(context)
    H->>D: lock the row, change it, stage the audit row
    H-->>X: result and revision
    X->>D: insert receipt, commit
    X-->>R: receipt
    R-->>B: receipt
  end
```

Why each step is there:

- **The advisory lock** makes two in-flight retries of the same command wait for each
  other. The second one then finds the first one's receipt.
- **The membership re-read** closes the gap between "allowed when the request arrived"
  and "allowed when the write commits".
- **The visibility check** keeps the generic `404` rule inside the lock, so a race cannot
  leak existence.
- **The capability check** refuses an operation its switch has turned off. The ungated
  operations are listed in one place in the code.
- **The receipt lookup** is the replay described above.
- **The handler** locks the row it changes with `SELECT ... FOR UPDATE`, so two different
  principals editing the same run also run one after the other. It stages the audit row.
- **The commit** belongs to the runner. A handler never commits. Every commit outside the
  runners is a line in `backend/session-commit-allowlist.txt`: the transaction fences of
  the background workers and the bulk loader, maintenance commands, and request-path
  commits that have not moved onto a runner. `make lint-session-commits` fails any other
  commit, and the list only shrinks.

The exact steps, file by file, for one example write are in `docs/agents/write-path.md`.
Decision: ADR-0002.

## Platform writes have their own runner

Metrics, units, roles, settings and user accounts belong to no workspace, so the
workspace runner cannot serve them: it has no workspace to lock or to own the receipt. A
second, smaller runner does the same work without a receipt. It checks live platform admin
authority, runs the handler, which stages the change and one audit row, and commits.

Credential writes, such as sign-in and password reset, run on a third runner with the
same bounded transaction and no authority check, receipt or idempotency key.

Decision: ADR-0003.

## Observations live in three layers

```mermaid
flowchart LR
  file[source file] --> raw[raw row] --> norm[normalized row] --> cur[curated row] --> plot[plots, exports, response jobs]
```

The rule that matters: **the curated row stands alone.** A reader of curated rows must not
need to join the normalized layer to interpret a value. In particular a missing value is
not a bare NaN. The curated row carries a **value condition**. It is `finite` when a number
is present. Otherwise it says why not: `nan`, `pos_inf`, `neg_inf`, `blank` or
`invalid_lexical`. A CHECK constraint makes `finite` true exactly when the value column
holds a number that is not NaN.

Under the decision in #1990 the retained file becomes the raw layer and PostgreSQL holds
one row per channel per generation, with times and values as arrays.

Decision: ADR-0004, superseded by the decision in #1990.

## Change is replacement plus a ledger

Current state lives in ordinary tables. Reprocessing a source writes a new generation of
raw, normalized and curated rows. In the same transaction the source's rows from every
older generation are deleted and those ingestion jobs are marked `superseded`, so a source
holds one generation and readers need no filter to find it. A time-series reprocess
replays the source's curation actions onto the new generation.

```mermaid
flowchart LR
  src[source] --> g1[generation 1: rows deleted, job superseded]
  src --> g2[generation 2: current rows]
  g2 --> reader[readers]
  g1 -. job status change .-> ledger[audit ledger]
```

Two writers change rows in place: a new run origin (elapsed time on every layer) and
unit-evidence restamping (normalized rows). Curation changes no measurement row. It
writes point overrides (the quality or the value of one source cell, reversibly), and a
reader applies them to the channel rows.

Every command that changes data appends one row to the audit ledger with the changed
fields before and after. The ledger is **append-only by privilege**: the application
role cannot update or delete its rows. The ledger is evidence. No product read joins it.

Facts that change without a new generation are held once per channel, not copied into
each row's JSON. Unit evidence is still in each normalized row's JSON (#1990).

Decisions: ADR-0005 and ADR-0009.

## The run lifecycle is four statuses in the database

```mermaid
stateDiagram-v2
  [*] --> draft: upload admitted
  draft --> completed: curated generation commits
  completed --> draft: empty ingestion leaves no curated data
  draft --> archived: DELETE /api/runs/id
  running --> archived: DELETE /api/runs/id
  completed --> archived: DELETE /api/runs/id
  archived --> draft: PATCH status
  archived --> completed: PATCH status, with a curated generation
```

A run is `draft`, `running`, `completed` or `archived`, and a CHECK constraint refuses any
other value. `completed` means a curated generation exists, not that the fermentation
ended. `running` is reserved for a future live-acquisition writer, and nothing moves a run
into it. Archiving is a status change through a command, not a deletion. The request is
`DELETE /api/runs/{id}`, but the server only changes the status: the run keeps its
observations, stays in its study and keeps its places in the study design, and cannot be
added to a new one. A `PATCH` only restores an archived run.

The moves in the diagram are the only ones. `RUN_STATUS` in `core/run_status.py` declares
them; a guard trigger on `runs` refuses any other pair, and an ORM write of one fails
before flush. Each writer moves the status as a compare-and-set on the status it read, so
a write from a stale copy matches no row, and each move writes an audit row with the
status before and after.

Decisions: ADR-0006 and ADR-0010.

## An ingestion job and its upload move only along declared pairs

An ingestion job is `pending`, `running`, `completed`, `failed`, `superseded` or
`dead_letter`; its uploaded file is `processing`, `completed` or `failed` and follows the
job. `INGESTION_JOB` and `UPLOADED_FILE` in `core/ingestion_status.py` list the moves,
and a guard trigger on each table refuses any other pair. A new canonical generation
supersedes only finished jobs. An operator retry always runs, and returns a failed upload
to `processing`.

Decisions: ADR-0010 and `docs/contracts/ingestion-worker.md`.

## A study moves only along its lifecycle actions

A study is `planned`, `active`, `completed`, `archived` or `legacy`. `legacy` holds a
status from before study planning, and an admin classifies it once; nothing moves a study
into it. `EXPERIMENT_ACTIONS` in `core/experiment_status.py` lists the moves each lifecycle
action makes, and binding or moving a run into a planned study makes the `start` move. A
guard trigger on `experiments` refuses any other pair, and an ORM write of one fails
before flush.

Decisions: ADR-0010 and `docs/contracts/study-planning.md`.

## A job moves only along declared pairs; a response job fails with a declared code

A job is `queued`, `running`, `succeeded`, `failed` or `cancelled`, and the last three
are terminal. `JOB` in `core/job_status.py` lists the moves; the job guard trigger refuses
any other pair, and an ORM write of one fails before flush. A scalar response job and an
artifact materialization are jobs, each with a subject row keyed by the job's id; its
triggers keep the subject immutable and tie its result to the job's success. A failed response job's code is a
`ResponseFailureCode`.

Decisions: ADR-0010, `docs/contracts/jobs.md` and
`docs/contracts/scientific-response-jobs.md`.

## Every waiting state has an owner, and the report finds the ones without

Sessions and delegated credentials have no move table. Each is one SQL predicate on the
database clock that every reader uses (`session_live`, `delegated_credential_live`). A
job holds its slot while it runs or while its backend is registered, until its job body
has returned, or its worker is lost, and its backend is confirmed absent. A storage reservation it did not publish is abandoned by
its own job body before that release, or by the reconciler after it when the worker died
first (ADR-0010, "Release exceptions and clocks").
`make stuck-states` lists, in one read-only transaction, the rows of each machine in
`db/stuck_states.py` that are past their deadline or whose owner is absent.

The scheme is not extended to other state columns. A machine that exists only to guard
other machinery goes when that machinery goes.

Decisions: ADR-0010 and `docs/ops/stuck-states.md`.

## Loaders are writers

A bulk load of synthetic or historical data writes each generation through the ingestion
pipeline, one whole channel at a time, and moves its run to `completed` through the same
publication step as an upload, with the same audit row. Samples and assay results go
through the product's sample writers; the loader does not do this yet (#1984). A loader
with its own row-building code would bypass
every guard, and rows whose run, source or acquisition disagree come from exactly that. An
assay result belongs to an assay acquisition, never to a time-series acquisition. The
database enforces this.

Decision: ADR-0007.

## Frontend reads are client-side queries with one key factory

The browser fetches through one HTTP client that attaches the workspace header and the
session. Every read is a TanStack Query whose response is typed from the OpenAPI document
or validated by a schema. A cache key that carries the run's `data_revision` comes from one
factory function per resource, so the revision is a key segment built in one place.
Every write goes through one hook that mints the idempotency key, keeps it while the
outcome is unknown, and invalidates the keys the command names. Server Components render
the page shell and hold no workspace identity; the data path is client-side.

Decision: ADR-0008.

## Where each kind of knowledge lives

Documents go stale when one file tries to hold facts that change at different speeds. Each
kind of fact has one home, and the home decides how it may change.

| kind of fact | home | how it changes |
|---|---|---|
| a decision and why | `docs/adr/NNNN-*.md`, dated | Decision and status edited in place; a replaced ADR is marked superseded; Context stays |
| a rule the code must keep | `docs/contracts/`, with a gate in CI where one is possible | edited in place with the change in behaviour |
| the rules agents follow | `AGENTS.md` | edited in place |
| a measurement | `docs/evidence/YYYY-MM-DD-*.md`, naming the commit and the command | never; a new measurement is a new file |
| a plan or progress | a GitHub issue labelled `spec` | edited and closed; `main` holds no plans |
| the words | `GLOSSARY.md` | edited in place when a term is sharpened |
| the mental model | this document | edited in place to match the ADRs |

A living document cites a measurement by its evidence file. It never copies the number,
so the number has one place to be right.
