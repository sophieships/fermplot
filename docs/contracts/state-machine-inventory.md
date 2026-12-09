# State Machine Inventory

**Status:** Locked on 2026-11-08
**Decision:** `docs/adr/0010-declared-status-moves.md`

This inventory places every machine in
`docs/evidence/2026-11-06-implicit-state-machines.md`, and the eight a census at
`390a1d314` (2026-11-07) found beyond it, that still exist: declared, enforced by a
hand-written guard, or left implicit. Paths are relative to `backend/app/`; migrations are named by number in
`backend/alembic/versions/`.

The evidence's 39 that remain are 4 declared, 15 enforced by a hand-written guard and 20
left implicit (11 backend, and 9 frontend in "Frontend client machines"); the census's
seven that remain are 2 enforced by a hand-written guard and 5 left implicit, 46 in all. Source
profile revisions, added since, are enforced by a hand-written guard, and the job is declared, 48 in
all. A materialization request, a response job and a preview are jobs. Their subject rows
have no states of their own, except a preview's payload delivery (below). The analysis run row is
not a machine, and states computed on read (artifact data, definition and render state,
report source and pin state, board citation state, prepared refresh status,
readiness status) have no stored moves and are not placed.

## Declared

| Machine | Declaration | Guard |
|---|---|---|
| Run | `RUN_STATUS` (`core/run_status.py`) | `fermplot_guard_run_status` (0052) |
| Ingestion job, uploaded file | `INGESTION_JOB`, `UPLOADED_FILE` (`core/ingestion_status.py`) | `fermplot_guard_ingestion_job_status`, `fermplot_guard_uploaded_file_status` (0057). A queued generation's queue state is its job of kind `ingestion`: `fermplot_check_ingestion_job` (0120) keeps that job in the generation's workspace and in flight exactly while the generation is `pending` ([ingestion worker](ingestion-worker.md)) |
| Experiment | `EXPERIMENT_STATUS` (`core/experiment_status.py`) | `fermplot_guard_experiment_status` (0060) |
| Job | `JOB` (`core/job_status.py`) | `fermplot_guard_job` (0093); [jobs](jobs.md). A materialization request is the subject row of a job: `fermplot_guard_artifact_request` and `fermplot_check_artifact_request_outcome` (0094) keep it immutable and published exactly when its job succeeded. A response job's `response_jobs` row is too: `fermplot_guard_response_job` and `fermplot_check_response_job_outcome` (0098) keep it immutable but for its result, set once, and with a result exactly when its job succeeded |
| Session, delegated credential | predicates only: `session_live`, `delegated_credential_live` | hand-written guards, below |

A declaration names the states, each allowed move, the actors who may make it and the
other columns the move sets. The guard trigger refuses, for every writer, a change of
state that its migration does not list as a literal pair. `guard_state_column` refuses an
ORM write of an unlisted pair before flush. Only the application checks the actor. A
writer makes a move with `transition`, a compare-and-set on the state it read and the
caller's other conditions, or under a row lock it holds, through `move_locked` or an ORM write.
`transition` and `move_locked` take no lock, so each caller keeps its own lock order.

`backend/tests/test_status_machines.py` makes every listed and unlisted move of each
declared machine against the database.

## Run status

A run starts as `draft`. Its status changes only along these moves.

| From | To | Who makes the move | Condition |
|---|---|---|---|
| `draft` | `completed` | ingestion, when a generation commits | the run holds an observation |
| `completed` | `draft` | ingestion | an ingestion left the run with no observation |
| `draft`, `running`, `completed` | `archived` | an admin, with `DELETE /api/runs/{id}` | |
| `archived` | `draft` | a scientist, with a `PATCH` of the status | |
| `archived` | `completed` | a scientist, with a `PATCH` of the status | the run holds an observation |

- Ingestion is the ingestion worker, a reprocess or the corpus loader.
- No part of fermPlot moves a run into `running`.
- A `PATCH` of the status only restores an archived run.
- Archive keeps observations, experiment membership and existing bindings. An archived run
  cannot take a new experiment binding.
- A writer changes the status only if the status is still the one that it read. If
  ingestion finds that an admin archived the run in the meantime, it leaves the status.
- Empty ingestion that moves a run from `completed` to `draft` sets its
  `ingestion_incomplete` mark. A status restore leaves the mark in place.
  A successful ingestion rerun clears the mark on a `draft` or `completed` run.
- A change of status does not increase the data revision.
- Each move adds one entry to the audit trail with the status before and after.

## Enforced by a hand-written guard

A machine has a `StateMachine` declaration when its catalogue entry had no move check in
the database and several writers move it: runs, ingestion jobs, uploaded files, experiments
and jobs. A machine whose rows a hand-written trigger already compared old with
new kept that trigger, because each one also checks what literal pairs cannot (identity
that never changes, a revision that advances, exit proof written once, a finished row
frozen), and a generated pair guard beside it would be a second copy of the same moves.
A machine with neither is under "Left implicit".

| Machine | Guard (migration) | What it refuses beyond a move |
|---|---|---|
| Preview payload delivery | `fermplot_guard_response_preview` (0100) | a changed request, digest, plan or deadline, a payload stored while its job is not `running`, a second payload; `release_preview_payload` (`services/response_preview.py`) clears it on the first read, so a payload is delivered at most once |
| Active pilot catalogue plan | `fermplot_guard_active_pilot_plan`, singleton CHECK (0023); registrations are immutable (`fermplot_refuse_change`, 0023) | a delete, an update whose `control_revision` does not advance by one, a second control row; `activate_registration` (`services/pilot_catalogue_plans.py`) moves the pointer under the row lock and audits it |
| Storage reservation | `guard_scientific_reservation`, `check_retained_reservations` (0022) | a delete, changed identity, remaining bytes that grow, any change once it leaves `active`, accounting that differs from the volume's |
| Artifact and board archive | `fermplot_guard_artifact` (0029), `fermplot_guard_board` (0030), `fermplot_guard_archived_board_child` (0069) | a delete, an edit of an archived artifact or board, an item or citation written under an archived board |
| Board item origin | `fermplot_guard_board_item` (0030) | changed identity, artifact or template provenance, any origin move but `template` to `detached`; position, binding, pins, caption and layout stay writable, and the guard runs on `UPDATE` only |
| Delegated credential | `delegated_credentials_immutable` (0031), revocation reason CHECK (0066) | The guard permits one update to revoke a credential. Liveness is `delegated_credential_live`. The [personal data runbook](../ops/personal-data-requests.md#delete-or-anonymize-the-rows) lets the database owner lock the table and suspend this guard in one transaction. The owner rewrites the name, secret hash and fingerprint of credentials pinned by receipts, revokes them, and restores the guard before commit. |
| User session | revocation pair and reason CHECKs (0054, 0066), `fermplot_guard_user_session_revocation` (0070) | a revocation without its time and reason, a revoked session's time or reason changed or cleared; liveness is `session_live` |
| Command receipt | `fermplot_refuse_update`, `fermplot_retain_experiment_history` (0016) | any update; a delete while its experiment exists |
| Unit binding, condition assignment | `fermplot_keep_lineage_identity` (0016) | any change but setting `unbound_at` or `superseded_at` once |
| Reference run | `fermplot_guard_reference_run_history` (0020) | any change but setting `removed_at` once, so a removed reference is never edited or restored |
| Curation action | reverser CHECK and one-applied-reversal index (0053), `fermplot_guard_curation_reverser_pair` (0061), `fermplot_guard_curation_action_status` (0070, 0072) | a reverser on an action that is not `reversed`, a `reversed` action with no reverser at commit, a second applied reversal, any status move but `applied` to `reversed` (an allow-list), a recorded reverser changed or cleared |
| Source profile revision | state and decision CHECKs, `trg_source_profile_revisions_immutable` and `trg_source_profiles_guard` (0085) | any change but `proposed` to `approved` or `rejected` once, with its decider, time and, for an approval, the digest seen (an allow-list); any delete; `decide_revision` (`services/source_profiles.py`) is the one writer and advances the profile, which its guard refuses once the profile is retired |
| Access request | vocabulary and approval-key CHECKs, one pending request per email (0055), `fermplot_guard_access_request_decision` (0070, 0072) | a second pending request, any status move but `pending` to `approved` or `declined` (an allow-list); the decision is a compare-and-set |
| Analysis run | vocabulary CHECK (0059) | any status but `completed`: every writer records a finished run, so it is not a machine |
| Invite and reset links | link and reset generations on the account (0058, 0065): a CHECK and `fermplot_guard_user_link_generations` refuse a generation that moves back; each link carries `typ`, `exp`, its generation and a password fingerprint, checked by `link_is_current` (`services/users.py`) | use after the password changes, after its account issues a newer link of its kind or retires its links, or after it expires |

## Left implicit

| Machine | What enforces it | Why it has no declaration | Tracking |
|---|---|---|---|
| Corpus load ledger and item | vocabulary CHECK | an operator runs each load; `make stuck-states` lists a load left `running` | none |
| Preparation admission | time CHECK, the live count in `admit_preparation`, the expiry sweep | a timestamp machine, with no move table; `make stuck-states` lists an expired one | none |
| Workspace | vocabulary CHECK | no API changes its state | none |
| Membership, user account, initiating authority | application code; `fermplot_guard_membership_workspace_status` (0073) refuses an active membership in a workspace that is not active | the auth spec owns them | #1372 |
| Metric mapping | pairing CHECK (0056) | its state is the pairing of `unit_resolution` and `unit_id` | none |
| Metric mapping kept by reprocess | application code: `KEPT_MAPPING` (`services/ingestion_pipeline.py`); `resolution_method` has no CHECK | one predicate shared by reprocess and applying newer channel rules (`docs/contracts/metric-identity.md`, "Metric mappings") | none |
| Metric review and active flags | application code: `POST /metrics/{code}/review` and `DELETE /metrics/{code}` (`api/endpoints/metrics.py`) | each flag moves one way, in one platform command that records a metric revision; the read path does not consult them (`docs/contracts/metric-identity.md`, "Metric identity") | none |
| Scientific unit review | application code: `apply_readiness_batch` (`services/scientific_readiness.py`) writes `unit_review` on the channel row that stores the point | a pinned decision, not a lifecycle: it counts only while its pins match the channel row (`docs/contracts/scientific-unit-evidence.md`), and its writer is an operator apply under the run lock and revision | none |
| Session token rotation | the session row lock in `rotate_session` (`services/sessions.py`); nothing in the database | a timestamp machine, with no move table: `current_token_id`, `previous_token_id` and `last_rotated_at` within `ROTATION_GRACE`, written only by `rotate_session` | none |
| Service principal | application code: `assert_live_system_authority` (`core/authorization.py`) refuses an inactive system identity | nothing in the app inserts a row or writes `is_active`, so deactivation has no owner | #1932 |
| Retired definitions | application code; a response definition's `NOT is_primary OR retired_at IS NULL` CHECK | writers retire and restore inside one batch to swap names or the primary flag under partial indexes (`services/experiment_design.py`, `services/experiment_responses.py`); the API refuses an edit of a retired definition with `409`, the database allows restoring one | none |
| MCP drafts | nothing; the adapter keeps them in memory (`mcp/journal.py`) | not stored; the server's receipt is the durable record | none |
| Frontend client machines | nothing; `state-vocabularies.test.ts` pins the server vocabularies they read, not their own states | [conventions](conventions.md), "State vocabularies"; named in "Census 2 (2026-11-08)" | #1940, #1944, #1945 |

## Census 2 (2026-11-08)

`docs/evidence/2026-11-08-implicit-state-machines-census-2.md` read the code at `7707466f1`
against this inventory. This section places what it found beyond the 48 above that still
exist, all left implicit: six stored sub-states, five machines outside the database and
twelve client machines, 71 in all. It also names the nine frontend machines counted above. Frontend
paths are relative to `frontend/src/`.

### Stored sub-states

| Machine | What enforces it | Why it has no declaration | Tracking |
|---|---|---|---|
| Job cancel request: `running` with `cancel_requested_at` | `fermplot_guard_job` keeps the marker once set; `chk_jobs_outcome` (0093) refuses it on a `queued` job; the heartbeat, `release` and `finish` read it | `JOB` declares `state` only; `request_cancel` (`services/jobs.py`) sets the marker under the row lock | none |
| Ingestion failure kind | application code; no CHECK on `failure_kind` | the claim clears it and the kind's `settled` hook writes it from the job's new state and code (`workers/ingestion.py`); it reaches the API as an open string | none |
| Upload failure cause | application code: `upload_metadata.ingestion_error` and `ingestion_error_code` | a sub-state of `UPLOADED_FILE`, set by the worker and the demotion and cleared in two places | none |
| Operator-retried flag | application code: `step_details.worker.operator_retry` | set once by `operator_retry` (`workers/ingestion.py`), never cleared, read when a later attempt publishes | none |
| Run demotion flag | moved with the run status in one audit row: `run_metadata.ingestion_incomplete` (`services/ingestion_artifacts.py`) | only the restore reads it; a run restored from `archived` to `completed` keeps it until a later rerun | none |
| Run origin kind | `chk_runs_origin_coherent`, the run row lock | `declared` is kept by one `if` in `synchronize_derived_run_origin` (`services/run_temporal_boundaries.py`); ingestion records its derived moves in the job's step details, not the audit ledger | none |

### Outside the database

| Machine | Holder | What enforces it | Tracking |
|---|---|---|---|
| Job thread set | `workers/job_threads.py` | the worker's `stopping` event; a thread's death ends the process | none |
| Reaper ownership | `JobReaper` (`workers/job_loop.py`) | lease token fences, and the claims its own loops run | none |
| Backend registration flag | `ClaimGuard` (`workers/job_backends.py`) | mirrors `backend_pid` | none |
| Uncommitted chunk installs | `services/retained_storage.py` | `reconcile_scalar_reservations` in the worker's reservation sweep | #1943 |
| Delegated request phases | `middleware/delegated_policy.py`, `core/delegated_policy.py` | the exit re-check, after a write may have committed | none |

The MCP drafts row also covers the adapter's credential, held until a `401 invalid_token`
discards it.

### Frontend

The nine are the run status list, artifact save result, runs filter builder,
set-password token, response job command, curation reversal job, active-run ingestion
banner, upload tracking and access request approval. The first
four now read a declared vocabulary or hold a union (`lib/run-status.ts`,
`features/artifacts/hooks/use-artifact-save.ts`, `filter-chip-bar.tsx`,
`set-password-form.tsx`). The other five stay implicit, as do twelve
more:

| Machine | Holder | Tracking |
|---|---|---|
| Response job command | `features/experiments/hooks/use-response-jobs.ts` | #1945 |
| Curation reversal job | `features/runs/hooks/use-curation-job.ts` | none |
| Active-run ingestion banner | `features/runs/hooks/use-active-run-ingestion.ts` | none |
| Upload tracking | `features/upload/hooks/use-upload-ingestion.ts`, the destination upload hooks | none |
| Access request approval | `features/access-requests/access-requests-view.tsx` | none |
| Experiment command, four copies | `use-experiment-action.ts`, `use-study-command.ts`, `experiment-authoring.tsx` | none |
| Run can move, five copies | `features/experiments/` | none |
| Mapping review panel | `features/runs/components/mapping-review-panel.tsx` | none |
| Prepared refresh auto-issue | `features/experiments/hooks/use-response-refresh.ts` | none |
| Comparison loader | `features/comparison/hooks/use-comparison-data.ts` | none |
| Experiment detail and results tabs | `features/experiments/experiment-detail-view.tsx`, `study-results.tsx` | none |
| Runs list fetch | `features/runs/runs-view.tsx` | none |
| Session revocation | `hooks/use-session-revocation.ts`, `components/session-boundary.tsx` | #1940 |
| Identity and workspace | `providers/auth-provider.tsx` | #1940 |
| Capability projection | `hooks/use-session-capabilities.ts`, `components/capability-gate.tsx` | #1944 |
| Publication review | `features/reports/components/publication-dialog.tsx` | none |
| Search recents | `components/modals/search-modal.tsx`, in localStorage | none |

`hooks/use-receipt-command.ts` holds one state object and is not placed. Two writers keep
their own keys instead: `board-text-cell.tsx` mints one per attempt (#1945), and
`use-agent-credentials.ts` keeps one across an edited resubmit. Six vocabularies the
frontend parses are not yet pinned to the snapshot (#1946).
