# Implicit state machines, 2026-11-06

A **state machine** here is any row, value or client variable that moves through named
states: a status column, a set of nullable timestamps whose combination means a state,
a flag, or a frontend union. It is **implicit** when no single place lists its states and
allowed moves. This file records every one found in the backend, the migrations and the
frontend at `e923e6999` (main, 2026-11-06), and what is wrong with each.

Method: read-only. Five Claude agents each read one area end to end (async jobs,
scientific execution, domain lifecycles, identity and plumbing, frontend). The
orchestrator re-read the code path of each finding marked **checked**. **Read** means one
agent read the whole path. **Suspected** means one link was not confirmed. No test or
query was run.

## Count and enforcement

47 machines, plus a dozen dialog-local states in the frontend that hold no durable data.
One machine has a transition table: the experiment lifecycle (`_SOURCE_STATES`,
`services/experiment_lifecycle.py:23-30`), and two other writers bypass it.

Where each machine's rules are enforced:

| Enforcement | Machines |
|---|---|
| Database trigger compares old and new rows | response job (full transition matrix, `0023_scientific_response_jobs.py:675-721`), contained attempt (`0023:723-766`), preview attempt (0026, 0027), storage reservation (`0022:141-158`), report export request and attempt (`0034:66-139`), artifact materialization request and attempt (`0029:214-297`), artifact and board archive (`0029:201-206`, `0030:101-105`), board item origin, delegated credential (`0031:197-220`), command receipt, unit binding, condition assignment, reference run |
| Application transition table | experiment, plus two pairing CHECKs on `legacy_status` and `archived_from_status` |
| Database checks vocabulary and column pairing only | ingestion job, uploaded file, corpus load and item, screening batch (only `published` is frozen) and attempt, run, curation action, metric mapping, workspace, access request, preparation admission, initiating authority |
| Application code only | membership, user account, invite and reset links, user session (no CHECK), retired definitions, MCP drafts, every frontend machine |

No migration reads `OLD.status` for runs, uploads, experiments or curation actions.

## Async jobs

**Ingestion job** (`models/core.py:1955-2061`): pending, running with a lease, running
with no lease (inline pipeline), completed, failed, superseded, dead_letter.
CHECKs on vocabulary, lease completeness and `completed_at`; deferred trigger
`trg_ingestion_jobs_lease_requires_running` (0014); unique index on the active job per
source; claim and reap with `SKIP LOCKED`; results fenced on owner and token
(`services/attempt_lease.py:43-68`).

- Read: `_replace_canonical_generation` (`services/ingestion_pipeline.py:1986-2000`) sets
  every other job on the source to `superseded` with no status predicate, including
  completed and dead-lettered jobs; it clears `terminal_failure` and keeps `failure_kind`.
- Read: the dedupe short-circuit (`ingestion_pipeline.py:305-339`) marks an operator
  retry `superseded` without running it when any completed job exists for the source.
- Read: `running` with no lease and `pending` with `terminal_failure` set are never
  claimed or reaped and hold the active-job index; no CHECK forbids them.
- Suspected: `failed` is no longer committed; retry of a `failed` row folded in by 0014
  dead-letters it with `invalid_worker_payload`.
- Read: active and terminal sets are written at `api/ingestion_queue.py:35`,
  `api/upload_sources.py:52, :186-196` (where `superseded` counts as live),
  `services/scientific_readiness.py:593, :795`, `api/endpoints/ingestion.py:51` and
  `workers/ingestion.py:742, :955-963`; exhaustion is decided at `workers/ingestion.py:627`,
  `:713` and `:1371`.

**Uploaded file** (`models/core.py:909`): processing, completed, failed; server default
`completed`. Vocabulary CHECK only.

- Suspected: `demote_empty_ingestion_artifacts` (`services/ingestion_artifacts.py:28-29`)
  writes `failed` from any state; only control flow keeps it off completed uploads.
- Read: a non-terminal failure leaves `processing` with an error in `upload_metadata`;
  operator retry requeues the job and leaves the upload `failed`.

**Corpus load ledger and item** (`models/core.py:2631-2742`). Vocabulary CHECKs, workspace
advisory lock, rows locked `FOR UPDATE`.

- Read: a rerun leaves stale `completed_at`, disposition and `run_id`
  (`db/corpus/loader.py:442, :479-485`); a crashed loader leaves the ledger `running` with
  no sweeper; ledger `pending` is never written.

**Report export request and attempt** (`models/reports.py:27-268`). Outcome CHECK and
guard triggers that freeze finished rows and raise `control_revision`.

- Read: worker presence is checked only at admission (`services/report_exports.py:96-101`);
  a queued request no worker serves has no exit.
- Read: requeue does not wait for the old render's exit proof; a late finalize after the
  reaper requeued writes `queued → queued` (`workers/export_control.py:519-526`);
  `released_at` and `exit_confirmed_at` are written and never read.

**Artifact materialization request and attempt** (`models/artifacts.py:644-892`). Guard
triggers, `uq_artifact_requests_live_version`, requeue only after release.

- Checked: the watchdog recovers only attempts from its own boot id and PID namespace
  (`workers/response_watchdog.py:91-92, :122-124, :145-146`); `response-runtime` sets no
  `pid:` (`docker-compose.prod.yml:91`), so after a container recreate the request stays
  `running`, refuses new requests with `409 artifact_materialization_in_flight`
  (`services/artifact_requests.py:124-137`), and cancel cannot end it.
- Read: `queued` with `cancel_requested_at` set is allowed, never claimed and never
  cancelled; the attempt's `cancel_requested_at` is not write-once.

**Screening import batch and attempt** (`models/screening.py:42-495`). Commit and outcome
CHECKs; a trigger freezes `published` only (`0032_screening_imports.py:455-476`); the
attempt table has no guard.

- Checked: `admit_commit` (`services/screening_imports.py:647-690`) refuses `published`,
  `queued` and `running` but not `failed`, sets `state='queued'` and keeps `failure_code`,
  which violates `(state = 'failed') = (failure_code IS NOT NULL)` in
  `chk_screening_batches_outcome` (`models/screening.py:149-155`).
- Read: `running` with no open attempt is never reaped; the reaper requeues without the
  backoff the refusal path applies; exhaustion is decided at `workers/screening.py:94`
  (`> max_attempts`) and at `:172`, `:222` (`decide()`).

## Scientific execution

**Response job** (`models/responses.py:42-52, :861-872`): queued, running, succeeded,
failed, cancelled; running has two hidden sub-states, cancel requested and retryable but
not released. The 0023 trigger lists every allowed move.

- Checked: stranded after a container recreate, as for artifacts; the job holds one of
  the workspace's two execution slots and its reservation
  (`services/scientific_admission.py:31-34`).
- Suspected: the heartbeat locks the attempt with a 2 s lock timeout while publication
  holds the row up to 60 s; the `DBAPIError` escapes `run_attempt`, which catches only
  `BrokenPipeError` (`workers/response_control.py:249-259, :514-518`,
  `workers/response_supervisor.py:161-176`); the preview supervisor catches everything
  (`workers/preview_supervisor.py:140-160`).
- Suspected: the response watchdog terminates a child whose supervisor is alive
  (`response_watchdog.py:360-370`; the artifact and preview paths back off at `:196-200`,
  `:278-281`); after a lease lapse the child reports `cancelled`, which is not retryable
  (`response_supervisor.py:255-262`).
- Read: a retryable failure whose child exit cannot be proven stays `running` with no
  timeout (`response_control.py:357-358`). The failure code is any 1 to 40 character
  string, against `docs/contracts/scientific-response-jobs.md:60`.
- Read: queued with `cancel_requested_at` is skipped and still counts against the queue
  limit; queued with `attempt_count=3` would insert `attempt_number=4` on claim and
  violate `chk_response_job_attempts_number`. No writer produces either.

**Contained attempt**, shared by response, preview and artifact attempts through
`workers/attempt_updates.py`: claimed, child recorded, finished, exit confirmed,
released. Write-once fields and a forward-only lease in `0023:723-766`.

- Read: "is live" is decided at `response_control.py:234`, `:520-531`,
  `response_supervisor.py:346` and `response_watchdog.py:329`, with lease and deadline in
  different orders, so one expiry is `lease_expired` (retryable) or `deadline_exceeded`
  (terminal). "Occupies a slot" is defined at `services/scientific_admission.py:47-62`,
  `response_watchdog.py:117-131` and `services/response_preview.py:257`.

**Preview attempt** (`models/responses.py:413-602`, guards 0026 and 0027).

- Checked: a stranded preview keeps its admission; two lock the principal out of every
  preparation (`scientific_admission.py:34, :65-70`).
- Suspected: a spawned but unrecorded child does not count as occupying, so expiry can
  delete the claimed row under it (`scientific_admission.py:256-263`).

**Preparation admission** (`models/responses.py:368-410`): active, expired, held,
finished, deleted. A time CHECK only.

**Storage reservation** (`models/retained.py:86-135`): active, published, abandoned;
`guard_scientific_reservation` forbids deletes and rising `remaining_bytes`.

- Checked: `store_scientific_chunk` adds the reservation to the in-process set
  `_chunk_install_started` before checking whether the chunk already exists
  (`services/retained_storage.py:349`); abandon then returns early (`:741`); the child's
  wall-time alarm and the post-grace kill skip cleanup (`workers/response_child.py:190-201,
  :268`); only upload reservations are reconciled (`reconcile_upload_reservations`, `:665`,
  `purpose == "upload"` at `:679`). `docs/ops/retained-storage.md:86` sets the alpha
  allowance at four 2 GiB scalar reservations.
- Read: the CHECK allows `abandoned` with bytes remaining; no writer produces it.

## Domain lifecycles

**Experiment** (`models/experiments.py:151-162`): planned, active, completed, archived,
legacy; transition table applied under a row lock with a revision check.

- Read: `experiment_membership.py:222-229` and `experiment_moves.py:233-240` write
  `planned → active` outside the table and without the start receipt.
- Read: the frontend table (`features/experiments/lifecycle.ts:21-36`) adds
  `run_count > 0` before complete; the API and MCP do not.
- Read: classifying a legacy experiment as archived leaves `archived_from_status` null, so it
  can never be restored as completed; classifying as completed leaves no snapshot and no
  `completed_at`.
- Read: editability is decided by bare status literals in about eight services
  (`services/experiments.py:285-291`, `experiment_moves.py:88-91`,
  `screening_imports.py:539`, `screening_publish.py:195`, `prepared_study.py:692`,
  `response_jobs.py:138`, among others) and `features/experiments/design-utils.ts:48-52`.

**Run status** (`models/experiments.py:301`): draft, running, completed, archived, plus
a demotion flag in `run_metadata`. Vocabulary CHECK.

- Read: PATCH moves any state to any non-archived state, `archived → running` included
  (`services/run_commands.py:68-108`).
- Read: four writers change status with no audit row (`workers/ingestion_result.py:33`,
  `services/ingestion_artifacts.py:40, :70`, `db/reprocess_uploads.py:182`,
  `db/corpus/entry_run.py:46`), against `docs/adr/0006-run-lifecycle.md` and
  `docs/architecture.md:274`.
- Suspected: `_publish_terminal_result` loads the run without a lock
  (`workers/ingestion.py:1125-1140`) and `ingestion_result.py:32-33` writes `completed`
  when its copy says `draft`, so a concurrent archive can be undone.

**Curation action** (`models/core.py:1137-1186`): applied, reversed, failed.

- Suspected: reversal reads the action without a lock (`services/correction_service.py:
  232-258, :323-324`) and the command lock is per idempotency key
  (`services/command_receipts.py:348-352`), so two reversals with two keys both apply.
- Read: an orphaned action stays `applied` and is replayed on every reprocess; no CHECK
  pairs `reversed` with `reversed_by_action_id`.

**Metric mapping** (`models/core.py:2107-2117`): unconfirmed (recreated on reprocess),
confirmed; `unit_resolution` resolved, unresolved and others.

- Checked: `mapping_snapshot` records `unit_resolution` and `unit_symbol_raw`;
  `restore_mapping_state` (`services/audit_snapshots.py:345-361`) restores neither, so a
  reversed remap can leave `resolved` with `unit_id` null, kept by reprocess because it
  stays confirmed (`ingestion_pipeline.py:712-723`).
- Suspected: an unconfirmed operator edit is deleted by the next reprocess
  (`ingestion_pipeline.py:1814-1817`).

**Artifact and board archive**: active, archived; archived is terminal in the database.

- Read: on an archived board, item and citation edits are refused only by `_guarded` in
  application code, against `docs/contracts/boards.md:36`.
- Suspected: a board can place an archived artifact, whose publication then always fails
  with `publication_artifact_archived`.

**Timestamp lifecycles**: unit binding (`unbound_at`), condition assignment
(`superseded_at`) and reference run (`removed_at`) are one-way in the database. Retired
definitions (`retired_at` on design units, factors, response definitions) are
application-only by design: writers retire and restore inside one batch to swap names
under partial indexes (`services/experiment_design.py:226-237`).

## Identity and plumbing

**Workspace** (`models/core.py:515`): active, archived, quarantined; no API changes it.

- Read: `assign_membership` (`services/users.py:309-376`) adds members to archived or
  quarantined workspaces, against `docs/contracts/workspace-ownership.md:126-128`.

**Membership** (`models/core.py:674-747`): active, inactive; role.

- Checked: revoke sets `is_active=False` and reactivation sets it back; neither touches
  delegated credentials, so a reactivated membership revives them.

**User account**: no password, has password, inactive; plus the demo-safe condition
(`core/demo_access.py:78-103`).

- Read: deactivation revokes sessions only.
- Read: `POST /users/{id}/invite` has no demo check (`api/endpoints/users.py:250-258`);
  accepting it sets a password on the demo account.

**Access request** (`models/core.py:750-796`): pending, approved, declined; decision by
compare-and-set.

- Read: check-then-insert with no unique pending index (`services/access_requests.py:
  112-127`); after one approval the duplicate always fails with 409 (`:225-226`).
  Approve sends no idempotency key.

**Invite and reset links**: JWTs with `typ`, `exp` and `pwf`, a fingerprint of the password
hash (`core/tokens.py:189-223`).

- Read: no revoke and no supersede; links revive after reactivation; an invite to an
  account with a password works as a 7-day reset (`services/users.py:236-238`,
  `api/endpoints/users.py:239-240`).

**User session** (`models/core.py:799-842`): live, revoked, expired but unmarked, purged.
No CHECK.

- Read: reads check only the JWT and `user.is_active` (`auth/authentication.py:479-521`); commands
  and refresh read the session row; a revoked session keeps reading for up to 15 minutes.

**Delegated credential** (`models/delegation.py:42-132`): live, suspended (any authority
off), expired, revoked. The stored row moves only to revoked.

- Checked: the holder's revoke (`services/delegated_credentials.py:268`) is the only
  writer of `revoked_at`; suspension ends when membership, user or workspace is turned
  back on; `docs/contracts/delegated-credentials.md:8-11` defines authority as the
  intersection with live membership and says nothing about revival.
- Read: liveness is decided at `auth/delegated_policy.py::_assert_live_workspace`,
  `auth/authorization.py:160-178, :260-274` and `services/delegated_credentials.py:49-54,
  :98-124`; `assert_command_credential_current` uses the application clock.

**Initiating authority** (`services/initiating_authority.py:13-38`): a snapshot of
`credential_expires_at`, kind, session and key fingerprint on about ten tables; a deadline
on job tables, frozen attribution elsewhere.

- Read: for a browser session `credential_expires_at` is the access token's `exp`
  (`auth/authentication.py:520`), so deferred work gets about 15 minutes and refresh never extends it.

**Command receipt and idempotency key** (`services/command_receipts.py:316-417`): unused,
in flight, committed. Receipts are immutable; deletes are refused while the linked
experiment exists.

- Read: deleting a receipt (demo reset, experiment cascade) returns the key to unused.

**MCP drafts** (`mcp/journal.py:15-90`): submitted, committed, refused.

- Read: a 401 for a write that committed marks the draft refused and drops the credential.

## Frontend

The frontend state lists match the backend for every job type except run status:
`lib/run-status.ts:2-6` adds pending, failed and aborted, which the backend never writes.

- Checked: a background artifact save returns `result.kind === 'artifact_request'`
  (`services/artifact_requests.py:176`); `features/artifacts/components/
  artifact-authoring.tsx:129` reacts only to `artifact`, so the dialog stays open with no
  message and a second Save creates a second artifact; `save-view-form.tsx:90-99`
  handles the case; `save-evidence-dialog.tsx:107-111` has the same gap.
- Read: the report export id (`features/reports/components/report-export.tsx:16-19`) and
  the curation reversal job id (`features/runs/components/curation-panel.tsx:206, :349`)
  live in component state; a reload loses them.
- Read: export polling stops for good on any fetch error
  (`features/reports/hooks/use-reports.ts:37-41`).
- Read: a `superseded` reversal is shown as a failure.
- Read: a second plain upload stops tracking the first
  (`features/upload/components/file-upload.tsx:242-244, :501`).
- Suspected: a plain upload whose job ends with no result stays on "processing"
  (`features/upload/hooks/use-upload-ingestion.ts:111-139`).
- Read: the screening `?batch=` view has no way back
  (`features/screening/screening-import-view.tsx:149, :192`).
- Read, low: the response job cancel message, the filter builder's stuck `loading`, the
  set-password `unavailable` dead end, the approve dialog left open on 409, the active-run
  ingestion banner after a refusal.

## Looked like machines, are not

`AnalysisRun.status` (only `completed`, at insert); `DataSource.ingested_at` (set at
admission); `Acquisition.identity_status` (immutable by trigger); report publication
(append-only); measurement quality (any direction by design); rate limits, capability
flags and attempt policies.
