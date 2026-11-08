# State Machine Inventory

**Status:** Locked on 2026-11-08
**Decision:** `docs/adr/0010-declared-state-machines.md`

This inventory places every machine in
`docs/evidence/2026-11-06-implicit-state-machines.md`, and the eight a census at
`02898cbd7` (2026-11-07) found beyond it: declared, enforced by a hand-written guard, or
left implicit. Paths are relative to `backend/app/`; migrations are named by number in
`backend/alembic/versions/`.

The evidence's 47 are 5 declared, 19 enforced by a hand-written guard and 23 left
implicit (12 backend, and 11 frontend in "Frontend state rules"); the census's eight are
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
| Board item origin | `fermplot_guard_board_item` (0030) | any change but detaching an item from its template |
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
| Screening batch and attempt | vocabulary CHECK; a trigger freezes `published` | screening takes bug fixes only; `make stuck-states` lists a stuck batch | #1486 |
| Corpus load ledger and item | vocabulary CHECK | an operator runs each load; `make stuck-states` lists a load left `running` | none |
| Preparation admission | time CHECK, `occupies_slot`, the expiry sweep | a timestamp machine (rule 1); `make stuck-states` lists an expired one | none |
| Workspace | vocabulary CHECK | no API changes its state | none |
| Membership, user account, initiating authority | application code | the auth spec owns them; a member can still be added to an archived workspace | #1372 |
| Metric mapping | pairing CHECK (0056) | its state is the pairing of `unit_resolution` and `unit_id` | none |
| Metric mapping kept by reprocess | application code: `KEPT_MAPPING` (`services/ingestion_pipeline.py`); `resolution_method` has no CHECK | one predicate, confirmed or `manual`, read only by reprocess; edits and snapshot restores set the method (`docs/contracts/metric-identity.md`, "Metric and unit edits are always manual (2026-11-07)") | none |
| Metric review and active flags | application code: `POST /metrics/{code}/review` and `DELETE /metrics/{code}` (`api/endpoints/metrics.py`) | each flag moves one way, in one platform command that records a metric revision; the read path does not consult them (`docs/contracts/metric-identity.md`, "Read-path uniqueness amendment (2026-09-02)") | none |
| Scientific unit review | application code: `apply_readiness_batch` (`services/scientific_readiness.py`) writes `metadata.scientific_unit_review` | a pinned decision, not a lifecycle: it counts only while its pins match the row (`docs/contracts/scientific-unit-evidence.md`), and its one writer is an operator apply under the run lock and revision | none |
| Report export worker registration | identity CHECK (0034) | a heartbeat registry: admission reads freshness from `heartbeat_at` (`compatible_worker_present`, `services/report_exports.py`), a stale row admits nothing, and `make stuck-states` lists a queued export no fresh worker serves | none |
| Session token rotation | the session row lock in `rotate_session` (`services/sessions.py`); nothing in the database | a timestamp machine (rule 1): `current_token_id`, `previous_token_id` and `last_rotated_at` within `ROTATION_GRACE`, written only by `rotate_session` | none |
| Service principal | application code: `_resolve_service_principal` (`core/auth.py`) and `_lock_live_credential` (`core/authorization.py`) refuse an inactive one | nothing in the app inserts a row or writes `is_active`, so deactivation has no owner | #1932 |
| Retired definitions | application code | writers retire and restore inside one batch to swap names under partial indexes (`services/experiment_design.py`) | none |
| MCP drafts | nothing; the adapter keeps them in memory (`mcp/journal.py`) | not stored; the server's receipt is the durable record | none |
| Frontend state rules | a test pins each to the snapshot | ADR-0010, "Frontend vocabularies and job polling" | none |
