# Implicit state machines, census 2, 2026-11-08

This census uses the definitions of `docs/evidence/2026-11-06-implicit-state-machines.md`
and adds two kinds of holder: state that lives in a process (a variable, a thread, a
mutable set, the order of messages on a pipe) and state kept in the browser. It compares
the code at `7707466f1` (main, 2026-11-08) with `docs/contracts/state-machine-inventory.md`
as locked that day, and records every machine the inventory does not place, every row that
no longer matches the code, and what is wrong with each. Backend paths are relative to
`backend/app/`, frontend paths to `frontend/src/`.

Method: read-only, from a worktree on Sophie's laptop (macOS). Five Claude agents each read
one area end to end, given the inventory
and the first census: job and identity tables, domain and content tables, backend state
outside the database, the runs, experiments and comparison features, and the rest of the
frontend. The orchestrator re-read the code path of each finding marked **verified**.
**Read** means one agent read the whole path. **Suspected** means one link was not
confirmed. A script listed every schema property and query parameter in
`docs/contracts/fixtures/golden/openapi.json` whose name contains `status`, `state`,
`outcome`, `freshness`, `kind`, `reason`, `code` or `mode` and whose enum has two or more
values, and compared them with
`frontend/src/lib/validation/__tests__/state-vocabularies.test.ts`. No test or query was run.

## Count

| Area | Found | Not placed by the inventory |
|---|---|---|
| Stored on rows | 6 | 6, each a sub-state of a machine the inventory places |
| Backend outside the database | 13 | 12; MCP drafts are placed |
| Frontend | 26: 18 implicit, 8 read a declared vocabulary or a union | the inventory counts 11 frontend machines and names none |

No table and no state column was added between `390a1d314` and `7707466f1`; migrations
0060 to 0070 tighten guards on placed machines. Four inventory rows no longer match the
code. Six snapshot vocabularies are not pinned.

## Stored on rows

**Response job cancel request** (`models/responses.py:864`): `running` with
`cancel_requested_at` set, then `cancelled`. `RESPONSE_JOB` declares `state` only.

- Verified: the cancel writer sets the marker on a running job under the row lock, outside
  `transition()` (`services/response_jobs.py:374-389`). The claims skip it
  (`workers/response_control.py:173, :189`), `finalize` sends it to `cancelled` before any
  requeue (`:357`), and the publication fence refuses it (`:547-548`).
- Read: `queued` with the marker is allowed by `fermplot_guard_response_job` (0068) and has
  no exit: no claim takes it and `make stuck-states` skips it (`db/stuck_states.py:281`), as
  it skips a queued materialization request with the marker (`:293-294`). No writer
  produces either. Open PR #1927 adds a CHECK refusing both.
- Read: "cancel requested" is tested inline at the four `response_control.py` lines above,
  `workers/response_supervisor.py:392` and `db/stuck_states.py:281`.

**Ingestion failure flag and kind** (`models/core.py:1890-1891`): retry scheduled,
dead-lettered, cleared.

- Verified: no CHECK covers `terminal_failure` or `failure_kind`
  (`alembic/versions/0003_add_ingestion_job_leases.py:49-55`).
- Read: the only writer of `true` is `_dead_letter` (`workers/ingestion.py:1472-1473`), so the
  flag repeats `status = 'dead_letter'`; the claim filter reads both (`:632`). The finder
  reports `pending` with the flag set (`db/stuck_states.py:191, :200`), which no writer makes.
  `failure_kind` reaches the API with an open vocabulary (`api/endpoints/ingestion.py:125`).

**Upload failure cause** (`upload_metadata.ingestion_error` and `ingestion_error_code`):
processing with a cause, failed with a cause, cleared.

- Verified: written at `workers/ingestion.py:1611-1612` and
  `services/ingestion_artifacts.py:72-73`; the clearing code is repeated at
  `workers/ingestion_result.py:26-27` and `services/ingestion_artifacts.py:50-51`.
  `fermplot_guard_uploaded_file_status` covers `status` only.

**Operator-retried flag** (`step_details.worker.operator_retry`).

- Verified: set once at `workers/ingestion.py:766`, never cleared, read at `:212` and
  `:1161`, where it changes how every later attempt of the generation publishes.

**Run demotion flag** (`run_metadata.ingestion_incomplete`,
`services/ingestion_artifacts.py:22`): absent, true. The first census named it; the
inventory's run row covers `RUN_STATUS` only.

- Verified: demotion sets it with `completed → draft` (`:62-94`) and the restore clears it
  with `draft → completed` (`:97-142`), each in the status move's audit row. A demoted run
  that is archived keeps it; a rerun's restore then logs and returns (`:121-129`); and
  `update_run`'s `archived → completed` (`services/run_commands.py:79`) leaves it true on a
  completed run until a later rerun. The restore is its only reader (`:111`).

**Run origin kind** (`models/experiments.py:306-307`): none, `derived`, `declared`.

- Read: `synchronize_derived_run_origin` moves none or derived to derived
  (`services/run_temporal_boundaries.py:348-371`); `declare_run_origin` moves any to declared
  (`:389-406`). Declared never returns to derived only because of the `if` at `:363-368`.
  `chk_runs_origin_coherent` pairs the columns. A derived move from ingestion writes no audit
  row; it is recorded in `ingestion_jobs.step_details.parse`.

## Inventory rows that no longer match the code

- Verified, **retired definitions**: response definitions have their own retire-and-restore
  swap (`services/experiment_responses.py:139-148, :211-222`) beside the CHECK
  `NOT is_primary OR retired_at IS NULL` (`models/responses.py:195`). The row cites only
  `services/experiment_design.py`.
- Verified, **scientific unit review**: besides the operator apply, a correction reversal
  (`services/correction_service.py:511`) and the replay of a reversal
  (`services/curation_replay.py:541`) replace `measurement_metadata` whole from the snapshot
  taken before the action (`services/audit_snapshots.py:301`). Suspected: a reversal of a
  correction made before a review was applied drops that review or restores an older one.
- Verified, **board item origin**: `fermplot_guard_board_item` (0030:113-131) freezes identity,
  artifact and template provenance and refuses an origin move but `template → detached`;
  position, binding, pins, caption and layout stay writable (`services/boards.py:637-648`).
  It runs `BEFORE UPDATE` only. Suspected: a document write that deletes an item and inserts
  it again (`:627-636`) can give it `template` origin.
- Read, **response job**: listed as declared, but the cancel request above is outside the
  declaration.

## Backend state outside the database

**Contained-child handshake** (response, artifact, preview): descriptor, child identity,
recorded identity, `GO`, one outcome line. Nothing declares the order.

- Read: one protocol, three implementations. The response and artifact child
  (`workers/child_handshake.py:16-39`) arms `signal.alarm` and reads an unbounded,
  unvalidated descriptor; the preview child (`workers/preview_child.py:216-267`) uses
  `setitimer` and a bounded, validated line.
- Verified: `FramedReader.read` checks the deadline and polls before it looks at its buffer
  (`workers/child_process.py:41-56`). `publish_materialization` finishes the request and not
  the attempt (`workers/artifact_control.py:483-485`), and `finalize_attempt` returns early
  on a finished request (`:582-583`). A deadline that passes between the publication commit
  and the read records `deadline_exceeded` on an attempt whose request `succeeded`.

**Supervisor attempt lifecycle** (response, artifact): spawned, handshaken, monitored,
cleanup.

- Verified: `stopping` is read only between attempts (`workers/response_supervisor.py:145`);
  the export supervisor reads it inside an attempt. The keeper waits 30 s for a consumer to
  stop (`workers/response_runtime.py:216`) against a 600 s wall deadline
  (`core/attempt_policies.py:97`).
- Read: SIGTERM reaches a child only after the supervisor has settled its report, so the
  child's `worker_stopped` (`workers/response_control.py:492`, `artifact_control.py:336`) is
  never recorded for these two families; a redeploy ends as `supervisor_lost`.

**Consumer keeper** (`workers/response_runtime.py:185-240`): running, exited, restarting,
stopped.

- Verified: a consumer that dies at start restarts every 2 s forever and only logs
  (`:202-209`). A raise from `Popen` (`:204`) ends the daemon thread. `wait(timeout=30)`
  (`:216`) can raise, and the remaining keepers are then not stopped and the engine not
  disposed (`:238-240`). Read: `stop()` racing a restart leaves the new consumer running.

**Watchdog ownership** (`workers/response_watchdog.py`): supervisor drives, watchdog
terminates, finalize with exit proof. Read: fenced by token and pidfd identity, no defect;
"may this attempt continue" is decided in four places with different rules (the three child
guards, the supervisor heartbeat, the watchdog's `_reason`, `fence_publication`).

**Export coordinator, guardian and render protocol** (`workers/export_supervisor.py:219-371`,
`workers/export_guardian.py:87-158`); the attempt directory on tmpfs means in progress.

- Verified: a report line that starts with `{` and is not JSON raises from
  `json.loads` (`export_supervisor.py:366`) past the `finally` (`:259-263`), so `_finalize`
  (`:267`) never runs and the worker exits. `expire_lost_attempts` recovers the attempt
  later. Read: export takes the last JSON line as its report; the other families take the
  first.

**Export worker heartbeat** (`workers/export_runtime.py:117-122`): registered,
heartbeating, retired. Verified: no handler; a `DBAPIError` ends the thread, the
registration goes stale, admission refuses exports, and the worker keeps claiming them.

**Ingestion worker thread set** (`workers/__main__.py`): ingestion, screening, session purge,
reservation sweep, one `stopping` event.

- Verified: a dead screening thread is logged once (`:84-93`); purge and sweep deaths are not
  observed. The sweep catches `SQLAlchemyError` and `OSError` only
  (`services/reservation_sweep.py:50`), the purge `SQLAlchemyError` only
  (`workers/session_purge.py:25`). A dead sweep leaves scalar reservations unsettled.
- Verified: a heartbeat failure calls `os._exit` (`workers/ingestion.py:891, :949`,
  `workers/screening.py:264`) and ends every thread's work in flight.

**Ingestion lease heartbeat** (`workers/ingestion.py:870-909`). Read: a lost lease is not
passed to the attempt, which runs until its fenced write raises `LeaseLostError`.

**Ingestion queue wakeup** (`workers/ingestion.py:488-589`): disabled, subscribed, backing
off. Read: every state has an exit.

**Backend registration flag** (`workers/response_control.py:486, :499-517`). Read: mirrors
`backend_pid`; a failed clear is read as an absent backend. Benign.

**Uncommitted chunk installs** (`services/retained_storage.py:46`), the set the first census
names as `_chunk_install_started`. Read: an entry left by a failure blocks the in-process
abandon; `reconcile_scalar_reservations` settles the reservation if the sweep thread lives.

**Delegated request phases** (`middleware/delegated_policy.py:53-74`,
`auth/delegated_policy.py::enforce_delegated_policy`). Read: a write can commit and then
answer 401; the MCP adapter then discards its credential, and its `submitted` draft has no
exit but a restart.

**MCP drafts** (placed). Read: `commit` and `refuse` do not check the current state
(`mcp/journal.py:56-76`, `mcp/tools.py:264-277`). Suspected: a retry refused with 403 or 404
marks a draft refused although the first send committed.

## Frontend

The eleven frontend machines the first census found, at `7707466f1`:

| Machine | State |
|---|---|
| Run status list (`lib/run-status.ts`) | four states, pinned to the snapshot |
| Artifact save result | explicit: `features/artifacts/hooks/use-artifact-save.ts:16-27` handles `artifact_request` |
| Report export | reads the declared open set; a succeeded export is not found after a reload (`features/reports/hooks/use-reports.ts:51`) |
| Runs filter builder | explicit union (`filter-chip-bar.tsx:33-58`); the stuck `loading` is fixed |
| Set-password token | explicit union; the `unavailable` dead end is fixed |
| Response job command | implicit, below |
| Curation reversal job | implicit, below |
| Active-run ingestion banner | implicit, below |
| Upload tracking | implicit, below |
| Screening import view | implicit, below |
| Access request approval | implicit (`access-requests-view.tsx:73-74`); a 409 now closes the dialog |

Implicit machines and their defects:

- Verified, **response job command** (`features/experiments/hooks/use-response-jobs.ts:122-132`):
  any command reuses the pending idempotency key (`:151`), so after an unconfirmed recompute
  a cancel, or a retry with a changed selection, goes out under the recompute's key. The
  server refuses a reused key with a different request (`services/command_receipts.py:250`),
  and the user never learns whether the recompute was queued.
- Read, **experiment command**, written four times (`use-experiment-action.ts:74-84`,
  `use-study-command.ts:84-97`, `experiment-authoring.tsx:103-109`, and the hook above): the
  pending key lives in React state, so a reload loses it. Suspected: a retried create
  duplicates.
- Read, **run can move**: decided in five places (`move-drafts.ts:46`,
  `experiment-run-unassign.tsx:85-86`, `experiment-runs-section.tsx:220`,
  `experiment-run-binding.tsx:129`, `binding-selection.tsx:90`).
- Read, **curation reversal job** (`features/runs/hooks/use-curation-job.ts:61-86`): a failed
  discovery read is never shown; `staleTime: Infinity` (`:77`) misses a reversal from
  another tab.
- Verified, **active-run ingestion banner** (`features/runs/hooks/use-active-run-ingestion.ts`):
  a reprocess from the mappings tab (`mapping-review-panel.tsx:229`) invalidates nothing
  (`hooks/use-ingestion-command.ts:27`) against a 5-minute `staleTime`
  (`lib/query-client.ts:21`); an access refusal fires `onSettled` (`:28`, `:36`).
- Read, **mapping review panel** (`mapping-review-panel.tsx:152-160`): an owed reprocess is
  lost on reload; a queued one is never tracked.
- Read, **prepared refresh auto-issue** (`use-response-refresh.ts:26-98`): "failed" is
  decided by literals (`:53-55`).
- Read, **comparison loader** (`features/comparison/hooks/use-comparison-data.ts:60-69`).
  Suspected: the stale-revision return (`:168-173`) after the chart was cleared (`:198`)
  leaves no chart, no error and nothing to retry.
- Verified, **experiment detail tabs**: untyped `useState('overview')` and
  `useState('matrix')` (`experiment-detail-view.tsx:64`, `study-results.tsx:74`), outside
  the URL.
- Read, **runs list fetch** (`runs-view.tsx:107-118`): consistent; no defect.
- Verified, **session revocation** (`hooks/use-session-revocation.ts`): `workspace_not_found`
  is handled only here (`:28`). The boundary navigates to `/login` softly
  (`components/session-boundary.tsx:14`), the principal in the root `AuthProvider`
  (`app/layout.tsx:62`) survives, and `login-form.tsx:39` sends an authenticated user to
  `/runs`, where the same workspace header fails again. Suspected: this repeats. The 401
  codes mostly take the API client's hard redirect first (`lib/api/client.ts:239-247`).
- Read, **identity and workspace** (`providers/auth-provider.tsx:142-153`). Suspected:
  sign-in during a retried load leaves `transitionInProgressRef` set (`:474`, `:348`) and
  workspace switching then does nothing. A navigation slower than 5 s leaves the new URL
  with the old principal (`:240-250`, `:397`).
- Verified, **capability projection** (`hooks/use-session-capabilities.ts:34-43`): with
  `retry: false` and `refetchOnWindowFocus: true`, one failed refetch makes
  `CapabilityGate` replace the page (`components/capability-gate.tsx:61-62`) and unmount
  unsaved drafts.
- Read, **upload tracking** (`features/upload/hooks/use-upload-ingestion.ts:59-64`): one
  `statusUnavailable` flag (`features/upload/upload-view.tsx:119`) is written by every
  tracker. Suspected: a reloaded destination upload comes back as a plain one
  (`use-open-uploads.ts:25-31`).
- Read, **publication review** (`publication-dialog.tsx:144-151`): `reviewedAgain` is set
  after a failed reload (`:262-265`); the server refuses the publish with 412.
- Read, **screening import view** (`features/screening/screening-import-view.tsx`): with
  `?batch=` set the form is hidden (`:149`) and nothing clears it; the batch poller retries
  errors forever (`use-screening-batch.ts:29`).
- Read, **localStorage recents** (`components/modals/search-modal.tsx:39, :104-107`): not
  scoped to a user or workspace, and kept after sign-out.

Read, other key handling: `features/boards/components/board-text-cell.tsx:139` makes a new
key per attempt and a 5xx shows no message (`features/artifacts/lib/artifact-refusals.ts:80-90`),
which was verified; `features/settings/hooks/use-agent-credentials.ts:56-63` keeps one key
across a refused, edited resubmit. The artifact preparation poller retries errors forever
(`features/artifacts/hooks/use-artifacts.ts:96`).

Verified, vocabularies the frontend parses that the pin test does not check: curation
`replay_outcome`, prepared-cell `freshness` and `freshness_reasons`, the artifact save result
`kind`, and the `status` filter of `GET /api/access-requests`, the `freshness` filter of
`GET /api/artifacts` and the `confirmation_state` filter of the metric mapping lists.

## Looked like machines, are not

`derived_metrics.stale` (written `False` at insert, `services/derived_metrics.py:573`, never
read; the API computes staleness, `:319`); `ingestion_upload_destinations`, manifest chunks
and sources, `response_job_batches.admission_kind`, report publication acknowledgements and
`artifact_versions` (immutable by trigger); `system_settings` (free key-value);
`ingestion_jobs.current_step` (a label); `is_primary` (a designation held by a CHECK, an
index and a trigger); board item `binding` and `layout` (replaced on every write);
exclusions, artifact freshness and the demo flag (computed on read); `runs.execution_kind`
(insert only); the FastAPI lifespan, the rate limiter and the capability registry.
