# ADR-0010: Each state machine is declared once and enforced in the database

Date: 2026-11-06. Status: delivered.

## Context

`docs/evidence/2026-11-06-implicit-state-machines.md` found 47 state machines. One, the
study lifecycle (`services/experiment_lifecycle.py`), has a transition table; the rest
have at most a CHECK on the vocabulary. The failures fall into two classes.

- **Illegal or unrecorded moves.** A run `PATCH` moves any status to any status
  (`services/run_commands.py:68-108`), experiment writers bypass the study transition
  table, four writers change a state without an audit row, and several read the state and
  write it back without a fence.
- **States with no exit.** A response attempt is stranded when the runtime container is
  recreated (#1744), a scalar storage reservation is never released when the child dies
  after a chunk install began (#1743), some queues have no worker, and a delegated
  credential comes back to life when its authority returns (#1746).

The strongest guard in the schema, `fermplot_guard_response_job` (revision 0023), refuses
illegal moves on response jobs and did nothing for the second class: a guard can refuse a
wrong move but cannot make a missing one happen.

State is written by commands on the two runners (ADR-0002, ADR-0003), by workers, by
loaders (ADR-0007), by migrations, and through `setattr` and dict updates
(`run_commands.py:89`, `api/endpoints/experiments.py:272`). The application role can write
every table. The four job families take their row locks in different orders. Publishing a
scientific response locks the file, then the capacity row, the budget, the reservation,
the job and the attempt; finalizing an attempt locks the job and then the attempt.

## Decision

1. **One declaration per machine**, in the module that owns its vocabulary
   (`core/run_status.py` for runs). It names the states, the allowed moves and the actor
   each move needs, the columns each move also sets, and the shared predicates (terminal,
   active, occupies a slot) as both Python and SQL. For each waiting state it names an
   owner and a deadline. A machine whose state is a combination of nullable timestamps
   (contained attempts, preparation admissions, delegated credentials) declares its
   predicates and its owner and has no move table.
2. **A move is one compare-and-set.** A `transition` helper checks the move against the
   declaration, sets the columns the move also sets, adds the caller's fences (current
   state, lease owner and token, revision) to the `WHERE`, and returns the fields before
   and after. The command stages its one audit row from them, last (ADR-0009). Zero rows
   matched is a typed refusal in a command. In a worker it is a no-op for a move made only
   if the row is still in its state, and an abort for a move a publication requires. The
   helper takes no locks, so each caller's lock order stands.
3. **The database refuses a move the declaration does not list.** Each machine has its
   own guard trigger, its allowed pairs written as literals in its migration, run
   `BEFORE UPDATE OF` the state column and only when the value changes. Existing guards
   stay. The actor a move needs is checked by the application only. A `core` test built
   from each declaration makes every listed and every unlisted move against the database.
   Rows a new constraint would refuse are corrected in the same revision or an earlier
   one, because a `NOT VALID` CHECK still refuses an update of an old row.
4. **An ORM write is checked where it happens.** An attribute hook on each declared state
   column refuses an unlisted move before flush, so a write through `setattr` fails in its
   writer's test, not only at the trigger.
5. **Holding ends at proven release, and releasing is its own step.** Occupying a slot is
   one predicate per machine. A resource an attempt held, such as a storage reservation or
   a preparation slot, is released after the attempt's release commits, in a separate
   transaction that takes the resource's locks in the resource's order. Reaching a
   terminal state and proving the process exited are different moves with different
   columns. An attempt is released only on evidence that its child exited
   (`docs/contracts/scientific-response-jobs.md`); a heartbeat that stopped is not that
   evidence.
6. **Every waiting state has an owner.** The owner is either a process, which sweeps its
   own states, or a human, in which case the state has no deadline. A sweep runs in the
   process that owns the state, so an absent consumer shows as missing sweeps instead of
   being covered by another process. Deadlines are compared with the database clock.
   `make stuck-states` lists, without writing, rows past their deadline and rows whose
   owner is absent.
7. **A computed state has one function.** Credential liveness and session liveness are
   each one SQL predicate on the database clock that every reader uses. Losing workspace
   authority revokes the delegated credentials it backed, and an admin can revoke them.
8. **The frontend takes vocabularies from the API.** State fields are `Literal` types in
   the response schemas, so the golden OpenAPI snapshot carries each vocabulary and the
   generated types refuse a state the backend does not declare. Polling a job goes
   through one hook.

## Rejected alternatives

- **A state-machine library.** It guards only the callers that use it. Workers, loaders,
  migrations and raw SQL also write.
- **Event sourcing.** The audit ledger already records each move (ADR-0009), and deriving
  state from it would put the ledger on the read path that ADR-0009 keeps it off.
- **One generic trigger reading a table of allowed moves.** The application role can
  write that table, it cannot express the timestamp machines or the response-job matrix,
  and the trigger would read columns dynamically on every update of the busiest tables.
- **A universal move function that sets the state and writes its own audit row.** The
  guarded tables move other columns with the state (revision, attempt count, finish time,
  failure code) and fence on owner and token. A second audit row per command breaks
  ADR-0009's one row and takes the chain-head lock before the command's other locks.
- **Releasing what a holder held in the transaction that ends it.** Finalizing locks the
  job and the attempt before the reservation, the reverse of publication's order.
- **Fencing a runtime instance by its heartbeat and `pg_terminate_backend`.** A stopped
  heartbeat does not prove the process exited, and the control engine opens a new
  connection for each write, so ending a backend does not stop the process.
- **A grep gate on state literals and assignments.** Writes through `setattr`, dict
  updates and SQL `update()` pass it, and tests that set up states would trip it.
- **One sweeper in the consumer loops.** A queue whose consumer is absent is one of the
  states it would have to find.

## What would show it wrong

- A machine whose moves cannot be written as listed pairs and the columns they set. It
  gets a hand-written guard, recorded in a dated section here.
- `make ci-scale` shows a guard trigger on ingestion jobs or measurements costs more than
  the corpus load can bear.
- A writer that needs more than one `transition` call for one move.
- `make stuck-states` on alpha lists a row a month after its machine is declared.

## Reversibility

Medium. Each machine's trigger is one revision and its declaration one module, so a
machine can leave the scheme without the others. The release step and the sweeps change
runtime behaviour and are undone machine by machine.

## Frontend vocabularies and job polling (2026-11-07)

This replaces rule 8's "the generated types refuse a state the backend does not declare"
and "Polling a job goes through one hook".

- **Vocabularies are pinned, not generated.** OpenAPI-to-Zod generation stays not done
  (#886, F-39). Each frontend state vocabulary is a closed `z.enum`, and a test reads the
  golden OpenAPI snapshot and checks that the vocabulary parses exactly the values the
  snapshot allows (`frontend/src/lib/validation/__tests__/state-vocabularies.test.ts`).
  Adding a value to a backend `Literal` and regenerating the snapshot fails that test
  until the frontend takes the value.
- **Each poller stops on its machine's terminal predicate.** The job pollers do not share
  a hook. They differ in cadence (the active-tab interval, a fixed interval, a backoff
  loop), in what a failed read does (stop, retry with backoff, keep the last data) and in
  what a finished job settles (a callback, a cached read, a component outcome), and one of
  them is not a query. What they share is the rule: a poller asks again only while the
  job it watches is in a non-terminal state of the vocabulary the API declares for it.

## Status filters (2026-11-07)

A list's status or state query parameter is typed with its machine's vocabulary, so a
value the machine does not declare is a `422`, never an empty or unfiltered page. The run
list and facets, both ingestion lists, the study list and a publication's export list
take the enum; the artifact, artifact request and board `state` parameters keep their
regex `pattern`. A frontend list
that reads a status from its URL keeps an undeclared value as an applied filter that
matches no row, shown in the filter chip that clears it, and never sends it to the API.

## Open and terminal states, bounded status reads (2026-11-07)

- **Each machine's open and terminal states are defined once.** They sit beside the
  machine's vocabulary in `frontend/src/lib/validation/`, and every poller, button lock and
  open-job list reads them from there. The vocabulary test checks that the two sets are
  disjoint and together parse exactly the values the snapshot allows, so a new backend
  state fails the test until it is classified as open or terminal.
- **The report export, curation reversal and run upload pollers give up after ten failed
  reads in a row** (`boundedStatusRetry` in `frontend/src/features/upload/ingestion-polling.ts`).
  Each keeps the last state it read, says the status could not be read, and offers a retry
  that is disabled while it reads. A command whose job was last seen open stays locked.

## Delivered shape (2026-11-07)

This records where the delivery departs from rules 1, 2, 3, 5 and 6, and which machines
it leaves implicit.

- **Declared machines.** Runs (`core/run_status.py`), ingestion jobs and uploaded files
  (`core/ingestion_status.py`), studies (`core/experiment_status.py`) and response jobs
  (`core/response_job_status.py`) each have a `StateMachine` with a move table, an ORM
  hook and a guard trigger. `guard_state_column` records each machine it guards, and
  `backend/tests/test_status_machines.py` takes its machines from that record, makes every
  listed and every unlisted move of each against the database, and checks that the guard
  trigger itself refused each unlisted one.
- **Locked writers assign the state column.** Run moves, study moves and the ingestion
  moves of a leased attempt go through `transition()` (`services/run_status_moves.py`,
  `services/experiment_lifecycle.py`, `services/attempt_lease.py`,
  `services/ingestion_pipeline.py`). The response job claim, cancel, requeue and finish
  (`workers/response_control.py`, `services/response_jobs.py`) and the ingestion claim,
  reaper and operator retry (`workers/ingestion.py`, `_stage_retry` in
  `api/endpoints/ingestion.py`) lock the row first, with `FOR UPDATE SKIP LOCKED` for a
  claim or a sweep, and assign the column through the ORM. Upload moves
  (`services/ingestion_artifacts.py`) run in the transaction of the job that owns the
  upload. The lock is the fence a compare-and-set would add; the ORM hook and the guard
  trigger still check each pair.
- **Timestamp machines declare predicates only.** Contained attempts
  (`services/attempt_state.py`), sessions (`session_live`, `core/auth.py`) and delegated
  credentials (`delegated_credential_live`, `core/delegated_credentials.py`) have no move
  table. The response and materialization attempt guards are hand-written: a request has
  one unreleased attempt, cancellation and exit proof are written once, a lease only moves
  forward, and a finished attempt does not change.
- **The response job guard stays hand-written.** `fermplot_guard_response_job` also
  checks that each update advances the control revision by one and that only the claim
  changes the attempt count (revision `response_count_20261107_01`), which literal pairs
  cannot express. Besides the moves `RESPONSE_JOB` declares, it accepts an update that
  keeps the state, such as a cancel request on a running job, as every machine's guard
  does.
- **Migrations refuse rather than correct.** Revisions 0053, 0056, 0063 and 0064 add
  their constraint over the stored rows, so a row that breaks it stops the upgrade
  instead of being corrected as rule 3 says. Every writer obeyed each rule before its
  constraint shipped, and on 2026-11-07 every preflight count on alpha, at revision 0047,
  was 0 for each revision through 0067. A correcting step would have had to choose which
  of two applied reversals, or which unit state, was right.
- **A preparation slot is released in its attempt's transaction.** A storage reservation
  is released after the attempt's release commits, as rule 5 says. A preparation admission
  is finished in the same transaction as its preview or materialization attempt's release
  (`workers/preview_control.py`, `workers/artifact_control.py`), after the attempt row.
  Every path that locks both locks the attempt first, so the shared transaction cannot
  deadlock, and a separate step would leave the slot counted live until `expires_at` if
  the process died between the two commits.
- **Owners and deadlines are not fields on `StateMachine`.** Each machine's owner check
  and deadline live in its finder in `db/stuck_states.py` (`MACHINES`), which reads each
  deadline from the policy that sets it (`core/attempt_policies.py`, the reservation
  sweep, the export worker's freshness, the admission expiry). An owner is a different
  thing per machine (a runtime boot and PID namespace, an advisory lock, a worker
  heartbeat, an active ingestion job) and checking it needs SQL over other tables; a
  deadline on the declaration would be a second copy of the policy.
- **Some deadlines are reported, not swept.** Queued response jobs, materialization
  requests and export requests have no sweeper. `make stuck-states` lists one that has
  waited one wall deadline plus one lease while its runtime claimed nothing in that same
  window, so an absent consumer shows in the report instead of being covered by another
  process. A queued screening batch is listed once its `available_at` is more than one
  lease past. An attempt whose child exit cannot be proven stays unreleased and listed,
  and its job is not failed. `docs/ops/stuck-states.md` names each machine's checks.

### Machines left implicit

| Machine | What enforces it | Why it has no declaration | Tracking |
|---|---|---|---|
| Screening batch and attempt | vocabulary CHECK; a trigger freezes `published` | screening takes bug fixes only; `make stuck-states` lists a stuck batch | #1486 |
| Corpus load ledger and item | vocabulary CHECK | an operator runs each load; `make stuck-states` lists a load left `running` | none |
| Preparation admission | time CHECK, `occupies_slot`, the expiry sweep | a timestamp machine (rule 1); `make stuck-states` lists an expired one | none |
| Workspace | vocabulary CHECK | no API changes its state | none |
| Membership, user account, initiating authority | application code | the auth spec owns them; a member can still be added to an archived workspace | #1372 |
| Metric mapping | pairing CHECK (0056) | its state is the pairing of `unit_resolution` and `unit_id` | none |
| Retired definitions | application code | writers retire and restore inside one batch to swap names under partial indexes (`services/experiment_design.py`) | none |
| MCP drafts | nothing; the adapter keeps them in memory (`mcp/journal.py`) | not stored; the server's receipt is the durable record | none |
| Frontend state rules | a test pins each to the snapshot | see "Frontend vocabularies and job polling" | none |
