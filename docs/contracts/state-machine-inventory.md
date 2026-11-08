# State Machine Inventory

**Status:** Locked on 2026-11-08
**Decision:** `docs/adr/0010-declared-state-machines.md`

This inventory places every machine in
`docs/evidence/2026-11-06-implicit-state-machines.md`, and the eight a census at
`02898cbd7` (2026-11-07) found beyond it: declared, enforced by a hand-written guard, or
left implicit. Paths are relative to `backend/app/`; migrations are named by number in
`backend/alembic/versions/`.

The evidence's 47 are 5 declared, 19 enforced by a hand-written guard and 23 left
implicit (12 backend, and 11 frontend in "Frontend client machines"); the census's eight are
2 enforced by a hand-written guard and 6 left implicit, 55 in all. The analysis run row is
not a machine, and states computed on read (artifact data, definition and render state,
report source and pin state, board citation state, prepared refresh status, screening
plate cells, readiness status) have no stored moves and are not placed.

## Declared

| Machine | Declaration | Guard |
|---|---|---|
| Run | `RUN_STATUS` (`core/run_status.py`) | `fermplot_guard_run_status` (0052) |
| Ingestion job, uploaded file | `INGESTION_JOB`, `UPLOADED_FILE` (`core/ingestion_status.py`) | `fermplot_guard_ingestion_job_status`, `fermplot_guard_uploaded_file_status` (0057) |
| Study | `EXPERIMENT_STATUS` (`core/experiment_status.py`) | `fermplot_guard_experiment_status` (0060) |
| Response job | `RESPONSE_JOB` (`core/response_job_status.py`) | `fermplot_guard_response_job` (0023, 0064, 0068), queued-row CHECK (0071) |
| Contained attempt, session, delegated credential | predicates only: `services/attempt_state.py`, `session_live`, `delegated_credential_live` | hand-written guards, below |

`backend/tests/test_status_machines.py` makes every listed and unlisted move of each
declared machine against the database.

## Enforced by a hand-written guard

A machine has a `StateMachine` declaration when its catalogue entry had no move check in
the database and several writers move it: runs, ingestion jobs, uploaded files, studies
and response jobs. A machine whose rows a hand-written trigger already compared old with
new kept that trigger, because each one also checks what literal pairs cannot (identity
that never changes, a revision that advances, exit proof written once, a finished row
frozen), and a generated pair guard beside it would be a second copy of the same moves.
A machine with neither is under "Left implicit".

| Machine | Guard (migration) | What it refuses beyond a move |
|---|---|---|
| Contained attempt (response) | `fermplot_guard_response_job_attempt` (0023) | changed identity or child, a lease or heartbeat moved back, cancellation or exit proof rewritten, a finished attempt changed, any edit after release |
| Preview attempt | `fermplot_guard_scientific_preview_attempt` (0026, 0027) | changed identity, a finished preview changed, any edit after release |
| Preview payload delivery | `fermplot_guard_scientific_preview_attempt` (0027) | a payload written back onto a finished preview, any edit of a released preview but clearing its payload and size; `release_preview_payload` (`services/response_preview.py`) clears it on the first read, so a payload is delivered at most once |
| Active pilot catalogue plan | `fermplot_guard_active_pilot_plan`, singleton CHECK (0023); registrations are immutable (`fermplot_refuse_change`, 0023) | a delete, an update whose `control_revision` does not advance by one, a second control row; `activate_registration` (`services/pilot_catalogue_plans.py`) moves the pointer under the row lock and audits it |
| Materialization request and attempt | `fermplot_guard_artifact_request` (0029), `fermplot_guard_artifact_attempt` (0029, 0063), queued-request CHECK (0071) | a delete, changed identity, an edited terminal request, a control revision that does not advance, cancellation rewritten, a queued request with a cancel marker, a fixed child changed, a lease moved back |
| Report export request and attempt | `fermplot_guard_report_export_request`, `fermplot_guard_report_export_attempt` (0034) | a delete, changed identity or child, an edited terminal request, a control revision that does not advance, exit proof rewritten, a finished attempt changed, any edit after release; export files are immutable |
| Storage reservation | `guard_scientific_reservation`, `check_retained_reservations` (0022) | a delete, changed identity, remaining bytes that grow, any change once it leaves `active`, accounting that differs from the volume's |
| Artifact and board archive | `fermplot_guard_artifact` (0029), `fermplot_guard_board` (0030), `fermplot_guard_archived_board_child` (0069) | a delete, an edit of an archived artifact or board, an item or citation written under an archived board |
| Board item origin | `fermplot_guard_board_item` (0030) | changed identity, artifact or template provenance, any origin move but `template` to `detached`; position, binding, pins, caption and layout stay writable, and the guard runs on `UPDATE` only |
| Delegated credential | `delegated_credential_immutable` (0031), revocation reason CHECK (0066) | any update but revocation, any update after it; liveness is `delegated_credential_live` |
| User session | revocation pair and reason CHECKs (0054, 0066), `fermplot_guard_user_session_revocation` (0070) | a revocation without its time and reason, a revoked session's time or reason changed or cleared; liveness is `session_live` |
| Command receipt | `fermplot_refuse_update`, `fermplot_retain_experiment_history` (0016) | any update; a delete while its experiment exists |
| Unit binding, condition assignment | `fermplot_keep_lineage_identity` (0016) | any change but setting `unbound_at` or `superseded_at` once |
| Reference run | `fermplot_guard_reference_run_history` (0020) | any change but setting `removed_at` once, so a removed reference is never edited or restored |
| Curation action | reverser CHECK and one-applied-reversal index (0053), `fermplot_guard_curation_reverser_pair` (0061), `fermplot_guard_curation_action_status` (0070, 0072) | a reverser on an action that is not `reversed`, a `reversed` action with no reverser at commit, a second applied reversal, any status move but `applied` to `reversed` (an allow-list), a recorded reverser changed or cleared |
| Access request | vocabulary and approval-key CHECKs, one pending request per email (0055), `fermplot_guard_access_request_decision` (0070, 0072) | a second pending request, any status move but `pending` to `approved` or `declined` (an allow-list); the decision is a compare-and-set |
| Analysis run | vocabulary CHECK (0059) | any status but `completed`: every writer records a finished run, so it is not a machine |
| Invite and reset links | link and reset generations on the account (0058, 0065): a CHECK and `fermplot_guard_user_link_generations` refuse a generation that moves back; each link carries `typ`, `exp`, its generation and a password fingerprint, checked by `link_is_current` (`services/users.py`) | use after the password changes, after its account issues a newer link of its kind or retires its links, or after it expires |

## Left implicit

| Machine | What enforces it | Why it has no declaration | Tracking |
|---|---|---|---|
| Screening batch and attempt | vocabulary CHECK; a trigger freezes `published`; `fermplot_guard_screening_running_attempt` (0074) refuses at commit a `running` batch with no open attempt for its receipt | screening takes bug fixes only; `make stuck-states` lists a stuck batch, and a `running` batch with no open attempt as `owner_absent` | #1486 |
| Corpus load ledger and item | vocabulary CHECK | an operator runs each load; `make stuck-states` lists a load left `running` | none |
| Preparation admission | time CHECK, `occupies_slot`, the expiry sweep | a timestamp machine (rule 1); `make stuck-states` lists an expired one | none |
| Workspace | vocabulary CHECK | no API changes its state | none |
| Membership, user account, initiating authority | application code; `fermplot_guard_membership_workspace_status` (0073) refuses an active membership in a workspace that is not active | the auth spec owns them | #1372 |
| Metric mapping | pairing CHECK (0056) | its state is the pairing of `unit_resolution` and `unit_id` | none |
| Metric mapping kept by reprocess | application code: `KEPT_MAPPING` (`services/ingestion_pipeline.py`); `resolution_method` has no CHECK | one predicate, confirmed or `manual`, read only by reprocess; edits and snapshot restores set the method (`docs/contracts/metric-identity.md`, "Metric and unit edits are always manual (2026-11-07)") | none |
| Metric review and active flags | application code: `POST /metrics/{code}/review` and `DELETE /metrics/{code}` (`api/endpoints/metrics.py`) | each flag moves one way, in one platform command that records a metric revision; the read path does not consult them (`docs/contracts/metric-identity.md`, "Read-path uniqueness amendment (2026-09-02)") | none |
| Scientific unit review | application code: `apply_readiness_batch` (`services/scientific_readiness.py`) writes `metadata.scientific_unit_review` | a pinned decision, not a lifecycle: it counts only while its pins match the row (`docs/contracts/scientific-unit-evidence.md`), and its writer is an operator apply under the run lock and revision; a correction reversal (`services/correction_service.py`) and the replay of a reversal (`services/curation_replay.py`) also replace `measurement_metadata` whole from the snapshot taken before the action | none |
| Report export worker registration | identity CHECK (0034) | a heartbeat registry: admission reads freshness from `heartbeat_at` (`compatible_worker_present`, `services/report_exports.py`), a stale row admits nothing, and `make stuck-states` lists a queued export no fresh worker serves | none |
| Session token rotation | the session row lock in `rotate_session` (`services/sessions.py`); nothing in the database | a timestamp machine (rule 1): `current_token_id`, `previous_token_id` and `last_rotated_at` within `ROTATION_GRACE`, written only by `rotate_session` | none |
| Service principal | application code: `_resolve_service_principal` (`core/auth.py`) and `_lock_live_credential` (`core/authorization.py`) refuse an inactive one | nothing in the app inserts a row or writes `is_active`, so deactivation has no owner | #1932 |
| Retired definitions | application code; a response definition's `NOT is_primary OR retired_at IS NULL` CHECK | writers retire and restore inside one batch to swap names or the primary flag under partial indexes (`services/experiment_design.py`, `services/experiment_responses.py`); the API refuses an edit of a retired definition with `409`, the database allows restoring one | none |
| MCP drafts | nothing; the adapter keeps them in memory (`mcp/journal.py`) | not stored; the server's receipt is the durable record | none |
| Frontend client machines | nothing; `state-vocabularies.test.ts` pins the server vocabularies they read, not their own states | ADR-0010, "Frontend vocabularies and job polling"; named in "Census 2 (2026-11-08)" | #1940, #1944, #1945 |

## Census 2 (2026-11-08)

`docs/evidence/2026-11-08-implicit-state-machines-census-2.md` read the code at `62d04479b`
against this inventory. This section places what it found beyond the 55, all left
implicit: six stored sub-states, twelve machines outside the database and twelve client
machines, 85 in all. It also names the eleven frontend machines counted above. Frontend
paths are relative to `frontend/src/`.

### Stored sub-states

| Machine | What enforces it | Why it has no declaration | Tracking |
|---|---|---|---|
| Response job cancel request: `running` with `cancel_requested_at` | `fermplot_guard_response_job` keeps the marker once set; the queued-row CHECK (0071) refuses it on a `queued` job; the claims, `finalize_attempt` and the publication fence read it | `RESPONSE_JOB` declares `state` only; `cancel_job` (`services/response_jobs.py`) sets the marker under the row lock | none |
| Ingestion failure flag and kind | application code; no CHECK on `terminal_failure` or `failure_kind` | `terminal_failure` repeats `status = 'dead_letter'`; `failure_kind` reaches the API as an open string | none |
| Upload failure cause | application code: `upload_metadata.ingestion_error` and `ingestion_error_code` | a sub-state of `UPLOADED_FILE`, set by the worker and the demotion and cleared in two places | none |
| Operator-retried flag | application code: `step_details.worker.operator_retry` | set once by `operator_retry` (`workers/ingestion.py`), never cleared, read when a later attempt publishes | none |
| Run demotion flag | moved with the run status in one audit row: `run_metadata.ingestion_incomplete` (`services/ingestion_artifacts.py`) | only the restore reads it; a run restored from `archived` to `completed` keeps it until a later rerun | none |
| Run origin kind | `chk_runs_origin_coherent`, the run row lock | `declared` is kept by one `if` in `synchronize_derived_run_origin` (`services/run_temporal_boundaries.py`); ingestion records its derived moves in the job's step details, not the audit ledger | none |

### Outside the database

| Machine | Holder | What enforces it | Tracking |
|---|---|---|---|
| Contained-child handshake | `workers/child_handshake.py`, `workers/preview_child.py`, the supervisors | pipe framing and the pidfd identity check, in three implementations | none |
| Supervisor attempt lifecycle | `workers/response_supervisor.py`, `workers/artifact_supervisor.py` | the attempt fences; a stop is read only between attempts | #1941 |
| Consumer keeper | `_ConsumerKeeper` (`workers/response_runtime.py`) | nothing; a crash loop only logs | none |
| Watchdog ownership | `workers/response_watchdog.py` | token fences and pidfd identity | none |
| Export coordinator, guardian and render protocol | `workers/export_supervisor.py`, `workers/export_guardian.py` | pipe framing; the attempt directory on tmpfs | #1942 |
| Export worker heartbeat | `workers/export_runtime.py` | nothing; the thread can end without a log | #1943 |
| Ingestion worker thread set | `workers/__main__.py` | one `stopping` event; only the screening thread's death is logged | #1943 |
| Ingestion lease heartbeat | `workers/ingestion.py` | the fenced final write | none |
| Ingestion queue wakeup | `workers/ingestion.py` | every state has an exit | none |
| Backend registration flag | `workers/response_control.py` | mirrors `backend_pid` | none |
| Uncommitted chunk installs | `services/retained_storage.py` | `reconcile_scalar_reservations` in the ingestion worker's sweep | #1943 |
| Delegated request phases | `middleware/delegated_policy.py`, `core/delegated_policy.py` | the exit re-check, after a write may have committed | none |

The MCP drafts row also covers the adapter's credential, held until a `401 invalid_token`
discards it.

### Frontend

The eleven are the run status list, artifact save result, report export, runs filter
builder, set-password token, response job command, curation reversal job, active-run
ingestion banner, upload tracking, screening import view and access request approval. The
first five now read a declared vocabulary or hold a union (`lib/run-status.ts`,
`features/artifacts/hooks/use-artifact-save.ts`, `OpenReportExportStateSchema`,
`filter-chip-bar.tsx`, `set-password-form.tsx`). The other six stay implicit, as do twelve
more:

| Machine | Holder | Tracking |
|---|---|---|
| Response job command | `features/experiments/hooks/use-response-jobs.ts` | #1945 |
| Curation reversal job | `features/runs/hooks/use-curation-job.ts` | none |
| Active-run ingestion banner | `features/runs/hooks/use-active-run-ingestion.ts` | none |
| Upload tracking | `features/upload/hooks/use-upload-ingestion.ts`, the destination upload hooks | none |
| Screening import view | `features/screening/screening-import-view.tsx` | none |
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
