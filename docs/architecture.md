# fermPlot architecture in plain words

This document says how the parts of fermPlot connect, in words a reader new to the code
can follow. Each part links to the contract that holds its rule and to the ADR that holds
the reason. `docs/README.md` says which document holds which type of fact. When this
document and a contract disagree, the contract is right and this document needs fixing.

## The two questions

Every part of the system must answer two questions in the same way.

- **Which version of this data did I read?** The answer is the **data revision** of the
  run.
- **Did my write occur exactly one time?** The answer is a **receipt**: the stored record
  of one accepted write.

Most of the rules below make these two answers the same in every part.

## The words

`GLOSSARY.md` defines the words of the lab domain, such as run, observation, generation,
source, acquisition, study, data revision and audit trail. Read it first. This list
defines the words that only the architecture uses.

- **Principal.** The person or program that acts. A person signs in. A program holds an
  API key, or it acts as the user who gave it a delegated credential.
- **Membership.** The record that gives one principal one role in one workspace.
- **Platform.** The part of the system that no workspace owns: metrics, units, organisms,
  species, roles, settings and user accounts. All workspaces of a deployment use the same platform data.
- **Platform admin.** The role that permits changes to platform data. It is separate
  from the workspace roles.
- **Deployment.** One running copy of fermPlot with its own database. A deployment
  serves one organization. Its workspaces are the teams of that organization.
- **Segment.** The link between one acquisition and the channel that supplies it.
- **Slot.** One of the limited number of jobs that a workspace can run at the same time.
- **Backend.** The database process that does the database work of one job.
- **Reservation.** A hold on storage space that a job takes before it writes a file.
- **Reconciler.** A process that removes the leftovers of work that stopped early.
- **Command.** One requested change to data. Its **operation** is the name of its kind,
  such as `run.archive`.
- **Idempotency key.** A random string that the client makes one time for each intended
  change. The client sends the same string on each retry of that change.
- **Receipt.** The stored record of one accepted workspace command. It names the result
  and, where one applies, the data revision that the command left.
- **Handler.** The function that does the domain work of one command.
- **Runner.** The function that puts the same checks and the same commit around each
  handler. There are three runners: one for workspace commands, one for platform
  commands and one for credential commands such as sign-in and password reset.
- **Capability.** A switch for the whole deployment that turns a group of operations
  off. An **ungated** operation is one that no capability can turn off.
- **Advisory lock.** A PostgreSQL lock on a number that the application selects. The
  lock stays until the transaction ends. Two transactions that ask for the same number
  run one after the other.
- **Corpus loader.** The script that loads synthetic runs in bulk (`db/corpus/loader.py`).

## The workspace is the boundary

Each row of private data belongs to one workspace. Only the members of that workspace
can see or change the row. A principal works in one workspace at a time, with one role. No
row in one workspace refers to a row in a different workspace.

```mermaid
flowchart LR
  subgraph platform [Platform, global]
    metrics[metrics, units, organisms, species]
    roles[roles]
    settings[settings]
    users[user accounts]
  end
  subgraph wsA [Workspace A]
    runA[runs, studies, files, observations, receipts, audit entries]
  end
  subgraph wsB [Workspace B]
    runB[runs, studies, files, observations, receipts, audit entries]
  end
  runA -. reads by id .-> metrics
  runB -. reads by id .-> metrics
  wsA x--x|no references| wsB
```

A reader can check the code against these statements:

- **The owner is a column.** A table that a workspace owns directly has a `workspace_id`
  column that is never null. Examples: runs, studies, uploaded files and sources. A child
  table has no workspace column. Examples: events, phases, samples and assay results. A
  child row belongs to the workspace of its parent through a foreign key. Composite
  foreign keys and triggers make sure that linked rows have the same workspace.
- **One selector.** The request header `X-Workspace-ID` is the only value that selects
  the workspace. A request body never names an owner.
- **Not visible means not found.** If the principal cannot see a workspace or an object,
  the server answers `404`. The answer does not show that the object exists. The server
  answers `403` only for an object that the principal can see but cannot change.
- **The database checks the workspace of linked rows.** A rule such as "an observation belongs to the
  workspace of its run" is a foreign key, a CHECK constraint or a trigger. Application
  code can do the check again to give a clearer message.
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

In the browser, the cached reads of the readings and the events of a run have the data
revision in their cache keys. When a newer data revision arrives, the browser removes
the cached readings that have the older one.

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
  S->>S: receipt for K exists, body matches
  S-->>C: 200, same receipt, header Command-Replayed: true
  C->>S: PATCH run, key K, body B2
  S-->>C: 409 idempotency_key_mismatch
```

- A retry with the same key and the same body returns the stored receipt. The server does
  no work. Before it returns the receipt, the server makes sure that the principal still
  has access.
- The server refuses the same key with a different body.
- The server requires a client key when a retry could apply a change twice.
  For routes with an optional key, the runner supplies one if the client sends none.
- A refused command changes nothing and leaves no receipt.

Rule: `docs/agents/write-path.md`. Reason: ADR-0001 and ADR-0002.

## One runner for all workspace commands

A handler does only the domain work. The runner does all other steps in a fixed sequence
inside one database transaction. The route gives the ids and the request body to the
handler, and then gives the handler to the runner.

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
    H->>D: lock the row, change it, stage the audit entry
    H-->>X: result and revision
    X->>D: insert receipt, commit
    X-->>R: receipt
    R-->>B: receipt
  end
```

The purpose of each step:

- **The advisory lock.** Two retries of the same command that arrive together wait for
  each other. The second retry then finds the receipt of the first.
- **The membership read.** The principal must have access when the write commits, and
  not only when the request arrives.
- **The visibility check.** It keeps the `404` rule inside the lock.
- **The capability check.** It refuses an operation that a capability turned off. One
  place in the code lists the ungated operations.
- **The receipt lookup.** It is the retry behavior that the section above describes.
- **The handler.** It locks the row that it changes with `SELECT ... FOR UPDATE`. Thus
  two principals who change the same run also run one after the other. The handler also
  prepares the entry for the audit trail.
- **The commit.** Only the runner commits. A handler never commits.

`backend/session-commit-allowlist.txt` lists each commit that is not in a runner. These
are the commits of the background workers, the corpus loader and the maintenance
commands, and the request commits that do not use a runner. `make lint-session-commits` fails for any
other commit.

Rule: `docs/agents/write-path.md` and `docs/contracts/workspace-writer-inventory.md`.
Reason: ADR-0002.

## Platform commands and credential commands have their own runners

Platform data belongs to no workspace. The workspace
runner cannot change them, because it has no workspace to lock and no workspace to own
the receipt. The platform runner does the same work without a receipt. It makes sure that
the principal is a platform admin now, runs the handler and commits. The handler prepares
the change and one entry for the audit trail.

Credential commands, such as sign-in and password reset, use a third runner. It has the
same limited transaction. It has no authority check, no receipt and no idempotency key.

Rule: `docs/contracts/workspace-writer-inventory.md`. Reason: ADR-0003.

## A reading has three layers

```mermaid
flowchart LR
  file[source file] --> raw[raw] --> norm[normalized] --> cur[curated] --> plot[plots, exports, response jobs]
```

fermPlot stores the readings of one channel together in one row, the channel row. Plots,
exports and response jobs read only the channel rows, and need no other row to
understand a value. A reading that has no number has a value condition that gives the
reason.

Rule: `docs/contracts/measurement-rw.md` and `docs/contracts/run-data.md`.
Reason: ADR-0004.

## A change replaces data and adds an audit entry

The ordinary tables hold only the current state. A reprocess of a source writes a new
generation. In the same transaction, fermPlot deletes the older generations of that
source and gives their ingestion jobs the status `superseded`. Thus a source has one
generation, and a reader needs no filter to find it.

```mermaid
flowchart LR
  src[source] --> g1[generation 1: rows deleted, job superseded]
  src --> g2[generation 2: current rows]
  g2 --> reader[readers]
  g1 -. job status change .-> ledger[audit trail]
```

A curation does not change the reading that ingestion made. fermPlot stores a quality
mark or a changed number as an override of one reading. It applies the override when it
reads the channel. A reprocess of a time-series source applies each curation again to the new
generation. If fermPlot cannot apply a curation again, it records the reason.

Each command that changes data adds its entries to the audit trail, with the changed
fields before and after. The database account of the application cannot change or delete an entry.
No product read uses the audit trail.

Rule: `docs/contracts/ingestion-worker.md` and `docs/contracts/measurement-rw.md`.
Reason: ADR-0005 and ADR-0009.

## A run status changes only along declared moves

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

The diagram shows all the moves. The request `DELETE /api/runs/{id}` archives the run:
the server changes only the status. A `PATCH` of the status only restores an archived
run.

`RUN_STATUS` in `core/run_status.py` declares the moves. A trigger on `runs` refuses any
other move. Each writer changes the status only if the status is still the one that it
read. Each move adds an entry to the audit trail with the status before and after.

Rule: `docs/contracts/state-machine-inventory.md`. Reason: ADR-0006 and ADR-0010.

## An ingestion job and its uploaded file change only along declared moves

An ingestion job is `pending`, `running`, `completed`, `failed`, `superseded` or
`dead_letter`. Its uploaded file is `processing`, `completed` or `failed`, and its status
follows the job. `INGESTION_JOB` and `UPLOADED_FILE` in `core/ingestion_status.py` list
the moves. A trigger on each table refuses any other move. A new generation replaces
only the jobs that have ended. A retry by an operator always runs, and it returns a failed
uploaded file to `processing`.

Rule: `docs/contracts/ingestion-worker.md`. Reason: ADR-0010.

## A study status changes only through its actions

`EXPERIMENT_ACTIONS` in `core/experiment_status.py` lists the moves that each action
makes. A binding, or a move of a run into a `planned` study, makes the `start` move.
Nothing moves a study into `legacy`. A trigger on `experiments` refuses any other move.

Rule: `docs/contracts/study-planning.md`. Reason: ADR-0010.

## A job changes only along declared moves

A job is `queued`, `running`, `succeeded`, `failed` or `cancelled`. The last three are
final. `JOB` in `core/job_status.py` lists the moves, and a trigger refuses any other
move. A response job and the job that makes a saved output are jobs. Each has a subject
row that has the id of the job. Triggers keep the subject row unchanged and connect its
result to the success of the job. A failed response job has a code from
`ResponseFailureCode`.

Rule: `docs/contracts/jobs.md` and `docs/contracts/scientific-response-jobs.md`.
Reason: ADR-0010.

## Each waiting state has an owner

Sessions and delegated credentials have no table of moves. Each has one SQL condition on
the database clock that all readers use (`session_live`, `delegated_credential_live`).

A job holds its slot while it runs, or while fermPlot has a record of its backend. The
slot becomes free when the code of the job returns. It also becomes free when the worker stops and fermPlot
confirms that the backend is absent. If a job reserved storage and did not publish it,
the code of the job abandons the reservation before the slot becomes free. If the worker stopped
first, the reconciler abandons it afterward.

`make stuck-states` lists the rows of each machine in `db/stuck_states.py` that are past
their deadline or that have no owner. It uses one read-only transaction.

Rule: `docs/ops/stuck-states.md` and `docs/contracts/jobs.md`. Reason: ADR-0010.

## A loader uses the product writers

A bulk load of synthetic or historical data writes each generation through the ingestion
pipeline, one full channel at a time. It moves the run to `completed` through the same
step as an upload, with the same audit entry. A loader that builds rows with its own code
does not go through the checks of the pipeline. An assay result with an
acquisition has an assay acquisition. The database refuses an assay result on the
acquisition of a time-series channel.

Rule: `docs/contracts/ingestion-worker.md`. Reason: ADR-0007.

## The frontend reads on the client with one key factory

The browser fetches through one HTTP client that adds the workspace header and the
session. A new read is a TanStack Query. Endpoints use generated OpenAPI response types
or validate the response with a runtime schema. One factory
function for each resource makes each cache key that holds a data revision. Thus only
one function puts the data revision into a key.

A new write goes through one hook. The hook makes the idempotency key, keeps the key
while the outcome is unknown, and then invalidates the cache keys that its caller
names. Server Components render the page frame and hold no workspace identity.

Rule: `frontend/README.md`, "Reads and writes". Reason: ADR-0008.
