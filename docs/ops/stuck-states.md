# Stuck states

```sh
make stuck-states
make stuck-states STUCK_ARGS='--boot-id UUID --pid-namespace-inode N'
```

`python -m app.db.stuck_states` needs `DATABASE_URL`, reads in one read-only transaction
and writes nothing. It prints one JSON report with a count per machine and one row per
stuck row, each with its `machine` and `stuck`: `past_deadline` or `owner_absent`.

- `storage_reservation`, `past_deadline`: active for longer than the owner sweep's age
  plus one interval (25 hours by default), so the sweep has run on it and left it, or
  the ingestion worker is not sweeping. The worker log names the reason.
- `contained_attempt`, `owner_absent`: an unreleased response, preview or artifact
  attempt claimed under another boot or PID namespace than the live runtime's
  ([Stranded attempts](response-runtime.md#stranded-attempts)). Run the report inside the
  response runtime so the local identity is the runtime's, or pass both identity options.
- `contained_attempt`, `past_deadline`: an unreleased attempt claimed in the live
  runtime's namespace whose lease or wall deadline (a preview's deadline) ended more than
  one watchdog pass ago (`RESPONSE_WATCHDOG_INTERVAL_SECONDS` plus 15 s, 20 s by default).
  A finished attempt stops renewing its lease, so this includes one whose child exit or
  backend absence is still unproven. A retryable failure then keeps its job `running`
  and its slot occupied; the watchdog retries the proof every pass and never fails the
  job. `terminal_reason`, `exit_confirmed` and `backend_registered` say which proof is
  missing; the runtime log names the process.
- `corpus_load`, `owner_absent`: a corpus load ledger still `running` while no session
  holds its workspace's corpus lock, so no loader is working on it. The next load of that
  workspace and corpus takes it over. A load that stopped at its `--limit` ends its
  ledger `limited` and is not listed.
- `ingestion_job`: `past_deadline` for a `running` job whose lease ended, or a `pending`
  job whose `available_at` passed, more than one lease (60 s) ago; `owner_absent` for a
  `running` job with no lease, or a `pending` job marked terminal or out of attempts,
  which no worker claims.
- `uploaded_file`, `owner_absent`: an upload still `processing` with no pending or
  running ingestion job.
- `response_job`, `owner_absent`: a `queued` job in a workspace with a free slot that has
  waited one wall deadline plus one lease (720 s) since it was queued or requeued, while
  the runtime claimed no response job in the last 720 s. A claim older than that does
  not hide the job. The runtime is down or `FEATURE_RESPONSES_ENABLED` is off; a
  disabled capability leaves jobs queued rather than failing them. Nothing sweeps a
  queued job; it waits until the runtime claims it or a scientist cancels it.
- `artifact_request`, `owner_absent`: a `queued` request out of attempts, or one that has
  waited 720 s while the runtime claimed no materialization in the last 720 s. Nothing
  sweeps it.
- `report_export`: `owner_absent` for a `queued` request out of attempts, with no export
  worker of its profile that heartbeat in the last 30 s, or that waited 150 s (wall
  deadline plus lease) while no export was claimed in the last 150 s. `past_deadline`
  for a `running` request whose attempt's lease ended more than one lease (30 s) ago;
  each worker poll requeues or fails such a request, so a listed one means no worker is
  polling.
- `screening_batch`: `past_deadline` for a `queued` batch whose `available_at`, or a
  `running` batch whose attempt's lease, ended more than one lease (300 s) ago; the
  screening worker claims and reaps only while `FEATURE_SCREENING_ENABLED` is on.
  `owner_absent` for a `running` batch with no open attempt, which the reaper never
  finds.
- `preparation_admission`, `past_deadline`: an admission expired for longer than the
  watchdog's one-minute cleanup age plus one pass, and held by no preview child or
  backend and no materialization attempt, so the watchdog's cleanup should have deleted
  it. The response runtime is not running its watchdog.

A machine adds its rows in `MACHINES` in `backend/app/db/stuck_states.py`.
