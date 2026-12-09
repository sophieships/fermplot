# Workspace Writer Inventory

**Schema boundary:** `docs/contracts/workspace-ownership.md`

How every database writer gets the workspace it writes into, which transaction commits
it, and who increments `runs.data_revision`. Paths are relative to `backend/`.

## Ownership

- Workspace ownership comes from the resolved request context or an explicit operator
  argument, never from a request body, a record name, a CSV column or a synthetic-data
  heuristic.
- A writer derives the workspace of a child row only through a parent relationship the
  database enforces as same-workspace.
- Queued work records its workspace when it is queued and never re-resolves it under
  another principal.
- Input IDs that are hidden or belong to another workspace fail with the generic `404`
  before any write, and the refusal reveals no partial counts.
- Time-series ingestion reads the global metric catalog through `resolve_column`
  (`app/services/column_resolution.py`).

## Workspace commands

Every workspace write route, except those under "Commits outside the runners", runs
through `run_scoped_command` (`app/api/command_routes.py`), directly or through
`run_command` (run-scoped targets), `experiment_command_response`
(`app/api/experiment_commands.py`) or `run_queue_command`
(`app/api/ingestion_queue.py`). ADR-0002 holds the decision and
`docs/agents/write-path.md` names the chain. Admission resolves the credential, active
workspace and role, including any delegated ceiling. The runner, `_execute_command`
(`app/services/command_receipts.py`), in one transaction under the command budget:

1. takes `pg_advisory_xact_lock` on (workspace, principal, operation, key);
2. checks the command's role against the admitted workspace context;
3. runs the route's visibility check, which answers the generic `404`;
4. refuses a disabled capability, unless the operation is in `UNGATED_OPERATIONS`;
5. replays a committed receipt for the same key with `Command-Replayed: true`, or refuses
   the same key with a different request as `409 idempotency_key_mismatch`;
6. runs the handler, which stages its rows and its strict audit row and never commits;
7. writes the receipt and commits once.

The request a receipt is compared against is the path parameters, the `If-Match`
precondition and the validated body with its defaults filled and aware datetimes in UTC
(`command_body`). A retry that sends a default or writes the same instant with another
offset therefore replays. A partial body, whose handler reads which fields were sent,
keeps only those fields, so an explicit `null` is a different request from an omitted
field.

An upload's request includes the checksum of its file, which the command otherwise knows
only after the file is streamed onto the retained volume under a reservation. So
`POST /api/upload` (`uploads.create` and `experiments.upload_destination`) and
`POST /api/source-files` (`source_files.stage`) look up their receipt before they reserve
or stream (`replay_retry`, `app/services/command_receipts.py`). When the key is taken,
they hash the file as it was received and, if the request matches, replay it as step 5
does, after steps 2 to 4 and under the command budget, with no reservation and nothing
streamed. A retry therefore
replays while the volume is full. A new key, or a key committed for another request,
reserves and streams as before: a full volume refuses it `409 retained_capacity_exhausted`
and writes nothing, and otherwise the command answers it.

The receipt is a command's only replay record, so its audit row carries no idempotency
key. The audit key table is global and a reserved key writes no second row, so an audit
key names one logical worker event, such as an ingestion attempt's
`<job>:<attempt>:<event>`, and is never a client's `Idempotency-Key`.

The runner draws the receipt id before the handler runs. Every audit row the handler
stages carries it as `receipt_id` and the caller's principal as `principal_id`, so a
receipt joins to its audit rows on `receipt_id`. `receipt_id` has no foreign key: the
audit row is staged before the receipt row, and the ledger outlives the rows it names
(ADR-0009).

The budget is `COMMAND_STATEMENT_TIMEOUT_MS` (default 15 s) and `COMMAND_LOCK_TIMEOUT_MS`
(default 5 s). A lock or statement timeout, a deadlock or an exhausted budget rolls back
and answers `409 command_busy` with `Retry-After: 1`.

A workspace write that creates an object, or whose repeat could store what the first
request did not, requires `Idempotency-Key` (`require_idempotency_key`,
`app/core/commands.py`): absent is `422 idempotency_key_required`. Any other write takes
`optional_idempotency_key`, and the runner mints the key of a request sent without one
(`docs/contracts/conventions.md`, "Idempotency keys"). Malformed is
`422 idempotency_key_invalid` on both. Each refusal comes before anything is written.
Delegated-credential revocation takes no header; its key is the credential id, so a
repeat replays the first revocation.

`run_queue_command` turns a violation of `uq_ingestion_jobs_active_source` into
`409 ingestion_already_active` after the rollback. Ingestion retry and reprocess, remap
and remap reversal queue their work through it; the ingestion worker applies that work.
A duplicate plain upload with `force_reprocess` queues a reprocess generation on the
existing source inside `uploads.create` and stages the same `ingestion_job` audit row as
`ingestion.reprocess`. When the source already has an active generation, it answers that
generation and writes no audit row.

Staging and deleting a source file (`app/api/endpoints/source_files.py`) run through the
runner as `source_files.stage` and `source_files.delete`; staging writes the tables the file
holds (`staged_source_file_layouts`) under the same receipt, and they go with the file. A
promotion into one run has no command of its own: `POST /api/upload` with `staged_file_id`
locks the staged row first in the upload's command (`claim_staged_file`,
`app/services/staged_source_files.py`) and deletes it where the command inserts the
upload. A split into one run per series is the command `source_files.split`
(`app/api/source_file_split_commands.py`), which claims the staged row the same way and
writes every series' run, source, job and intent under its one receipt.
A batch is the command `source_files.batch` (`app/api/source_file_batch_commands.py`),
which writes only its rows, and each of its files is then its own `uploads.create` command
(`app/api/source_file_batch_ingest.py`) that claims the staged row, writes the run, source,
job and any intent, and records the row's outcome in the same transaction.

Source profiles (`app/api/endpoints/source_profiles.py`) are written by five commands on
the runner: `source_profiles.create`, `source_profiles.propose_revision`,
`source_profiles.approve_revision`, `source_profiles.reject_revision` and
`source_profiles.retire`. `source_profiles.import_library_entry`
(`app/api/endpoints/profile_library.py`) creates a profile from a library entry through the
same handler as `source_profiles.create`, after resolving the entry's rules. A proposal and
an approval read their example's preview before the command, after `replay_command`, so a
replay never previews again. Their `replay_command` runs the route's visibility check
before it looks up the receipt, as step 3 precedes step 5, so a reused key on a hidden
profile or revision is the generic `404`. The handler locks the profile and re-checks its state. An upload or a split that names `source_profile_revision_id`
share-locks the revision's profile in its command (`approved_revision`,
`app/services/source_profiles.py`) and records the revision on each data source it
inserts (`docs/contracts/source-profiles.md`). Its state is checked after step 5, so a
retry of a committed upload or split replays once the profile is retired or its rules
are stale. `data_source.channel_rules.apply` (`app/api/channel_rules_commands.py`)
share-locks the revision's profile the same way, moves the source's rules pin and queues
a reprocess through `run_queue_command`.

`PUT /api/experiments/{experiment_id}/analysis-plan` runs through
`experiment_command_response` with the scientist role.
The revision and its experiment change commit under the same receipt. Commands that
first use analysis conventions write the first-use pin with their existing experiment
change. See the [analysis plan contract](analysis-plan.md).

Vessels use `vessels.create`, `vessels.update` and `vessels.delete` for equipment
records and `run.vessel.set` for the run link. Vessel commands audit under `vessel`.
The assignment audits under `run`. A demo reset deletes the workspace's vessels
after its runs and clears the vessel command receipts.

## System commands

`system_recompute_state` is a global singleton. Migration 0141 seeds it and
`app/services/system_recompute.py` is its runtime writer. The worker serializes
checks across processes and records the generations, status and workspace counts.
The [response jobs contract](scientific-response-jobs.md#system-recompute) defines
when it admits work.

`execute_system_command` in `app/services/system_recompute.py` uses the workspace
runner for `experiment.responses.system_refresh`. This operation alone accepts
the system identity. The runner checks the active workspace and the active
identity with plain reads, and applies the regular visibility and responses
capability checks. Workspace role checks and global platform commands refuse the identity.
The database excludes it from memberships and platform role grants and limits its
receipts to this operation.

The command can queue refresh jobs for planned, active and completed experiments.
Only a job with the system credential can publish to a completed experiment's live
response pointer. Its completion snapshot and pins remain fixed.

An admission commits the system's receipt and a response-job audit row with the
cause. A refused system command rolls back, then the bounded runner commits a
`refuse` audit row targeting `system_command` and naming the attempted operation.
The audit transaction retries once on `command_busy`. If the audit still fails,
the caller receives the original refusal with an audit failure note, and the
server logs the audit error.

## Platform commands

Platform and credential writes have no workspace owner. Both use
`run_global_command` (`app/services/global_commands.py`, ADR-0003), which commits
once under the command budget and applies the route's error translation after
rollback. Platform writes cover settings, units, metrics, organisms, species, user
administration and access-request decisions. `require_platform_admin` supplies the
admitted role. The runner:

- takes the serializer the route passes, if any. The serializer must take a
  transaction-scoped lock such as `pg_advisory_xact_lock`.
- runs the handler, which stages its changes and any global audit rows with `strict=True`.

It writes no receipt, so each audit row carries the caller's `principal_id` and a null
`receipt_id`. Admission refuses an invalid credential or a missing admin grant.
An admitted delegated credential reaching the runner receives `401 credential_revoked`.
A refused system identity's attempt gets its own audit row named by `audit_operation`.
Contention answers `409 command_busy` with `Retry-After: 1`. A catalogue handler
answers `404` for a code that does not exist.

Serializers in use:

| Writers | Serializer |
| --- | --- |
| The five metric catalogue writes in `app/api/endpoints/metrics.py` | `pg_advisory_xact_lock(advisory_lock_key("metric_catalog"))` |
| The two organism catalogue writes in `app/api/endpoints/organisms.py` | `pg_advisory_xact_lock(advisory_lock_key("organism_catalog"))` |
| The two species catalogue writes in `app/api/endpoints/species.py` | `pg_advisory_xact_lock(advisory_lock_key("species_catalog"))` |
| The six user administration writes in `app/api/endpoints/users.py`, and access-request approval | `lock_identity_writes` (`app/services/users.py`) |
| `PUT /api/settings/{key}`, `PUT /api/units/{unit_id}`, access-request decline | None; the setting update locks its `system_settings` row and the unit edit takes `lock_rate_catalogue_write` inside the handler |

The `metric_catalog` lock serializes only the HTTP writers. The seeds, canonical-unit
adoption and the catalogue operator commands rely on the unique constraints instead.

Access-request approval accepts an optional `Idempotency-Key`. The request row is its
receipt: approval stores the key and request hash on it, so the same decider sending the
same key and options again answers the original decision (the same request, account and
invite) with `Command-Replayed: true`. The account in that answer is read again, so it
shows the account's current profile.

## Credential commands

The public credential writes (sign-in, sign-out, refresh, demo entry, request access,
accept invite, forgot password and password reset, in `app/api/endpoints/auth.py` and
`app/api/endpoints/auth_recovery.py`) use the global runner's credential authority.
The handler checks any credential or proof the caller supplies and rechecks it after
locking the account when required. These routes store no receipt or `Idempotency-Key`. With
`identity_errors`, contention answers `503 auth_service_busy` with `Retry-After: 1`
and other database errors answer `503`, both committing nothing. Refresh sets
`commit_refusal` so a `CommittedRefusal` commits a revocation before answering
(a reused refresh token, an exceeded session lifetime or an unsafe demo account).

Credential writers lock the `users` row before any `user_sessions` row: sign-in and
password replacement lock it for update, refresh share-locks it.

## Commits outside the runners

`_execute_command` and `execute_bounded_command` are the only sanctioned committers.
Every other commit under `app/` is written as a `<session>.commit()` call or a
`with <session>.begin():` block, the two forms `make lint-session-commits` can see, and
is a line in `session-commit-allowlist.txt`, which the lint enforces and which only
shrinks. The rules for the writers
that commit on their own:

- **Preparation slots.** Typed scientific queries, artifact and template previews and
  artifact command preparation take one `scientific_preparation_admissions` row through
  `app/api/admission.py`, on short control transactions separate from the request
  session, the read-only scientific snapshot and the command transaction. The row holds
  no scientific evidence and expires on its own.
- **Response preview.** `POST /api/experiments/{experiment_id}/responses/preview`
  (`app/api/endpoints/response_preview.py`) must commit its admission and its `preview`
  job before the worker's preview loop can claim it, so admit, release and cancel are
  separate bounded transactions that each commit once. Admit enqueues the job through
  `enqueue_unreceipted` (`app/services/jobs.py`), with a null `receipt_id`, under the
  authority resolved at admission. Release checks current authority with plain reads
  because the route waited for a worker. It clears the payload and commits the clear
  with every refusal. These transactions write no receipt or audit row.
- **Staged source file expiry.** `sweep_expired_staged_files`
  (`app/services/staged_source_files.py`), first in the ingestion worker's hourly
  reservation sweep (`app/services/reservation_sweep.py`), deletes every staged source
  file past its `expires_at` that no promotion has locked, in every workspace, in one
  `storage_transaction` with no receipt or audit row. It then removes each file and abandons its reservation; a failure
  there leaves the reservation to the upload reconciler.
- **Upload cleanup failures.** When `cleanup_upload_file` (`app/api/upload_files.py`)
  cannot unlink an upload writer's file, one transaction of its own records the path on
  the request's upload reservation (`upload_cleanup_failures`) and writes the strict
  `cleanup_failed` audit row, with no receipt. If the audit row cannot be written,
  neither commits and the cleanup raises, whatever `AUDIT_STRICT` is.
- **Scientific job workers.** The worker's job-kind threads
  (`app/workers/job_threads.py`, `job_loop.py`, `response_*`, `preview_control.py`,
  `artifact_control.py`) commit their own transactions. A job kind's control writes go
  through `transact` (`app/workers/job_queue.py`), which uses the bounded command runner.
  Every write names the attempt's claim token, so a superseded owner matches no row; the
  workspace comes from the claimed row; the worker restores the initiating authority
  (`app/services/initiating_authority.py`) and checks it with plain reads before
  reading science and before publishing a result.

## Run data revisions

`runs.data_revision` identifies a run's plot and comparison inputs
(`docs/contracts/run-data.md`). The transaction that commits a change to those inputs
increments it once per distinct run whose persisted state changed, through
`bump_run_data_revisions` (`app/services/run_data_revisions.py`), in the same transaction
as the scientific writes. Pipeline, sample, correction, temporal-boundary and bulk-insert
primitives never increment on their own; they return the affected run IDs to the owner.

| Owner | Increments when |
| --- | --- |
| Ingestion worker, `_publish_terminal_result` (`app/workers/ingestion.py`) | It publishes completed ingestion, assay, reprocess, remap or remap-reversal work: once for the source's run, with the job's terminal result. Claim, lease, retry, reap and failure transactions do not increment. |
| Curation commands (`app/api/curation_responses.py`, `mutation_response`) | A quality mark, restore, value edit or reversal changes persisted state: once per run in the action's `changed_run_ids`. An identical value or a ledger-only change does not. |
| Run commands (`app/services/run_commands.py`) | An event is created or its declaration changes, the operation mode declaration changes, a phase is created, a phase update changes it, a declared origin moves the run's time columns, or the organism or strain changes. One command that changes several of these increments once. Rename, description, status, restore and archive do not. |
| Sample commands (`app/services/sample_commands.py`) | A sample or assay result is created or corrected. Sample kind declarations check the run data revision under the same lock. |
| Clock alignment commands (`app/services/clock_alignment.py`) | A data source's clock alignment is declared or withdrawn. Declaring an aligned source and withdrawing from an unaligned one do not. |
| Run gas-source command (`app/services/run_gas_sources.py`) | Declaring or correcting a run's gas source writes one `run_gas_source` audit row and advances the run's data revision once ([Off-gas rates](run-data.md#off-gas-rates)). An identical declaration leaves the revision unchanged. |
| Run volume-source commands (`app/services/run_volume_sources.py`) | A run's volume source is declared, replaced or removed (`run-volume.md`). Declaring the same source again and removing from a run with none do not. |
| Run solution commands (`app/services/run_solutions.py`) | A run's solution is declared, replaced or removed (`run-solutions.md`). Replacing it with the same composition does not move the revision. |
| Run solution addition commands (`app/services/run_solution_additions.py`) | A stated addition is added to or removed from a solution without a channel (`run-solutions.md`). |
| Opening amount commands (`app/services/run_opening_amounts.py`) | A single-run or experiment declaration writes `run_opening_amounts` through `run_scoped_command`. The command advances each changed run's data revision and writes its run audit entry in the receipt transaction. |
| Run calibration commands (`app/services/run_calibrations.py`) | `declare_calibration` and `remove_calibration` write `run_calibrations` through `run_scoped_command`. A declaration, replacement, or removal writes one `run_calibration` audit row and advances the run's data revision once. An identical declaration leaves the revision unchanged ([Run calibrations](run-calibrations.md)). The inline pH and [DO](reactor-gas.md#oxygen-transfer) declarations write the run through the same runner, with before and after values in the run audit. |
| Vessel commands (`app/services/vessels.py`) | An assignment changes the run's vessel, or an edit changes a vessel named by the run. Identical writes leave the run's revision unchanged ([Run calibrations](run-calibrations.md#vessels-and-scale-descriptors)). |
| Operator commands (`db/corpus/loader.py`, `db/reprocess_uploads.py`, `db/adopt_canonical_units.py`, `services/scientific_readiness.py`, `services/unit_evidence_restamp.py`) | Once per changed run, in the transaction that commits that run's change. A dry run, an unchanged run and an already completed corpus entry do not increment. |

Queue and job state, mapping edits without reprocessing, deviation notes, audit or
ledger rows alone, analysis results, global catalogue, identity
and settings changes, and experiment, design, membership and artifact commands never
increment. A new run starts at the database default of zero.

## Scientific response, preview and artifact jobs

The request side (`app/api/endpoints/experiment_responses.py`, `artifacts.py`) queues
jobs on the workspace runner; the workers publish results under the token fence above.
`docs/contracts/scientific-response-jobs.md` and `docs/contracts/artifacts.md` hold the
job rules, and a publication never increments a run's data revision.

Response publication (`app/workers/response_publication.py`) is the sole writer of
`experiment_response_value_changes`. It appends the evidence in the pointer move's
transaction. The experiment's deletion cascades to its change rows.

`docs/contracts/jobs.md` holds the rules of the one `jobs` table. A command enqueues on
its own transaction through `enqueue` (`app/services/jobs.py`), so the job commits with
the receipt. Artifact materialization is the first kind: `enqueue_request`
(`app/services/artifact_requests.py`) writes the job and its request row together.

## Measurement writers

The ingestion worker owns the transaction that writes raw, normalized, curated and channel
rows, through `IngestionPipeline` (`app/services/ingestion_pipeline.py`); the corpus loader and
`db/reprocess_uploads.py` call the same pipeline. Curation commands write point overrides
through `app/services/correction_service.py` and change no measurement row.
`docs/contracts/measurement-rw.md`, "Channel rows" and "Point overrides", holds the storage
rules.

After a generation commits, three writers update its channel rows, and no other writer
does:

- a change of the run's time origin (`app/services/run_temporal_boundaries.py`) rewrites
  `time_hours` and its summary columns, and marks the rows of a relative source projected;
- the unit-evidence operator command (`app/services/unit_evidence_restamp.py`) rewrites
  `unit_evidence`;
- the readiness command (`app/services/scientific_readiness.py`) writes `unit_review`.

## Identity and credential writers

- User administration and access-request decisions are platform commands (above). Each
  stages its identity audit row (`app/services/identity_audit.py`) with `strict=True`;
  access-request decisions are recorded under target type `access_request`, account and
  invite rows under `user`. The sign-in password rehash writes no audit row: it stores the
  same password under new hash parameters. Session lifecycle (sign-in, refresh, sign-out,
  demo entry and refresh's committed revocations) writes none either; its `user_sessions`
  rows are the record.
- Revoking a membership sets `workspace_memberships.is_active` to false; the row is kept.
- `users.link_generation` (invite links) and `users.reset_generation` (reset links) retire
  earlier links. Issuing an invite, deactivating an account, and accepting an invite or
  resetting a password raise both (`retire_links`); a reset request raises only the reset
  generation (`retire_resets`). Access-request approval signs its invite at the new
  account's starting generation, so a replayed approval signs the same link.
- Delegated credentials: `docs/contracts/delegated-credentials.md` holds who may mint and
  revoke them and which identity writes revoke them in the same transaction.
- Operator commands that grant, re-role or reactivate a membership (`db/bootstrap_admin.py`,
  `db/ensure_demo_workspace.py`, `db/ensure_demo_user.py`, `db/ensure_demo_author.py`) record it through
  `assign_recorded_membership` (`app/services/users.py`), with `strict=True`, in their own
  transaction; a grant that changes nothing records nothing. A corpus replacement
  (`db/corpus/replace.py`) records each account's move as `membership_revoked` in the
  retired workspace and `membership_assigned` in its replacement; a service principal's
  membership is moved without a record. These commands run with no principal.
  The development seed (`db/seeds/runner.py`), which refuses outside
  `ENV=development`, writes its persona memberships without audit.

## Operator commands

- A command that writes workspace data takes an explicit workspace (`--workspace`, by UUID
  or slug through `resolve_workspace` in `app/db/corpus/workspace.py`) and refuses
  omission. The corpus loader entrypoint (`db/load_demo_corpus.py`) also refuses a
  workspace that is not active.
- A global catalogue command (`db/adopt_canonical_units.py`, `db/pilot_catalogue.py`,
  `db/rate_activation.py`, `db/seeds/runner.py`) receives no workspace. Canonical-unit
  adoption repairs assays in every workspace at once, deriving each one's workspace
  through its run and writing that run's audit row under it.
- `services/scientific_readiness.py`, run by `db/scientific_readiness.py --apply`, is the
  only writer of unit reviews: `unit_review` on a channel row and
  `scientific_unit_review` metadata on an assay result.
- `db/operator_database.py` only reads; `db/test_database.py` manages disposable test
  databases.

## Audit trail

- A command stages its audit rows in the transaction that commits its change. The
  operation determines the `before` and `after` snapshots. A snapshot over the size
  limit holds a preview and its original length. A settings or run edit that leaves its
  target unchanged stages no audit row.
- The application role holds `SELECT` and `INSERT` on `audit_logs`, its partitions and
  `audit_idempotency_keys`, and no `UPDATE` or `DELETE`
  (`_revoke_audit_mutation_privileges`, `app/db/app_role.py`, applied at each role repair).
- The [personal data runbook](../ops/personal-data-requests.md) uses the database owner's
  existing privileges to redact one verified person's audit rows on a deletion request.
  It clears the IP address and browser name on matched rows. It removes email, name
  and generated workspace labels from snapshots whose target belongs to the person.
  Rows, actor names and other event details stay in the trail so it still shows who
  made each change.
- Audit inserts use no chain-wide lock. A duplicate audit key can wait for the original
  insert.
- The global audit list allows platform admins to read entries across workspaces. A
  workspace admin can read their workspace's entries in its audit list and run export.
  The audit writer reads the existing entry for a duplicate key. Receipt replay reads
  the receipt.

## Enforced elsewhere

- Signed-in users can read the current or a numbered analysis convention version. The
  [conventions contract](analysis-conventions.md) describes both global reads and the
  database rule that keeps their versions immutable.
- Schema changes and the frozen baseline: `docs/pre-v0-1-migration-policy.md`.
- The run status vocabulary and archive as a status: ADR-0006 and `chk_runs_status`.
- Session revocation reasons, the finality of a revocation and of an access-request
  decision, one pending request per address, and link generations only moving forward:
  database constraints and triggers on `user_sessions`, `access_requests` and `users`.
- Artifact dependency edges and the storage guards a new storage-key pin must extend:
  `docs/contracts/artifacts.md`.
