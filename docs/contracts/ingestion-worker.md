# Ingestion worker contract

**Related contracts:** [Jobs](jobs.md), [Source interpretation](source-interpretation.md),
[Measurement reads and writes](measurement-rw.md), [State machine inventory](state-machine-inventory.md)

An ingestion generation turns a source's retained file into observations. Its row in
`ingestion_jobs` holds its status, steps, failure and result. Queued work has a
`jobs` row of kind `ingestion` with the same ID. That row holds the attempts,
due time and lease.

## Job statuses

- The enqueue function inserts a `pending` generation and a `queued` job in the
  caller's transaction. A command supplies its context, and the job names its
  receipt. A host command supplies a principal through `host_operator`.
- A queued generation stays `pending` until its job ends. Readers and status
  filters use `IngestionJob.live_status`, which reads `running` when the job does.
  A generation the pipeline runs inline has no job and stores `running` itself.
- The partial unique index `uq_ingestion_jobs_active_source` allows one `pending`
  or `running` generation per source. The source's workspace owns the job.
- The database checks that each ingestion job has a generation in its workspace
  and that the job is active exactly while the generation is `pending`. It refuses
  a job deletion that leaves its generation `pending`. Deleting the generation
  deletes its job. A direct write can still leave a `pending` generation without
  a job. Probe J2 reports such rows.
- `IngestionJob.job_attempt` reads the shared job's attempt count. An inline
  generation reports zero.

`INGESTION_JOB` in `app/core/ingestion_status.py` declares the generation moves.

| From | To | Writer |
| --- | --- | --- |
| `pending` | `running` | pipeline, starting an inline run |
| `pending`, `running` | `completed` | pipeline |
| `running` | `failed` | pipeline |
| `pending`, `running` | `superseded` | pipeline, skipping duplicate work |
| `pending` | `dead_letter` | worker, when the shared job ends in failure |
| `failed`, `dead_letter` | `pending` | operator retry |
| `completed`, `failed`, `dead_letter` | `superseded` | pipeline, at canonical replacement |

The ORM and a database trigger check these moves. A `completed`, `failed` or
`dead_letter` generation has a `completed_at`. Canonical replacement preserves the
older generation's completion time. An uploaded file follows the moves in
`UPLOADED_FILE` under the same checks.

## Lease and claim

- The worker uses the shared job loop. Queuing a generation wakes an idle ingestion
  thread when the queuing transaction commits. The thread also polls every five
  seconds by default, so a job whose wake never arrives waits for the next poll.
  `INGESTION_WORKER_POLL_SECONDS` sets the interval.
- A shared claim adds one attempt and issues a lease token. In that transaction,
  the ingestion kind sets the generation's step to `claimed` and clears the previous
  attempt's failure. It records `IMAGE_TAG` as provenance, as an inline run does.
- `INGESTION_WORKER_LEASE_SECONDS` defaults to 60. The shared watch renews the lease
  after each third of its length. It skips a renewal if another transaction holds
  the job row during the attempt's final commit.
- A database failure during renewal ends the process with exit code 70. A failed
  rollback also ends the process. The process exits with 70 if the watch stays open
  for ten seconds after the body returns.
- A graceful stop lets active ingestion finish. Ingestion sets no SQL or wall
  deadline in the shared loop. Its science session has a 30-minute statement timeout
  and a 15-minute idle transaction timeout.
- The scientific transaction holds a share lock on the job. The reaper skips that
  job while the transaction is open. If an attempt stops renewing but keeps issuing
  short statements, an operator must stop the process to release it.
- Lease deadlines and retry due times use the database clock. The pipeline records
  its start and completion times from the same clock and uses them in its audit
  entries. After a database error, the worker records the failure after rollback.

## Progress during an attempt

The worker commits its steps and start time on a separate connection. An observer
can see the current step and lease change while the scientific rows remain private.
After a crash the last committed step remains visible.

Each progress or failure write checks the token on the shared job. The final write
also needs an unexpired lease. The worker locks the job at that check and commits
its successful outcome with the generation, scientific rows and run revision.
Progress and final writes wait at most two seconds for locks and five seconds for
statements. The final commit uses the scientific transaction's timeouts.

Before publishing a receipted job, the worker checks the initiating actor's current
authority with plain reads. Remaps and their reversals require scientist authority.
Other jobs require technician authority. Host commands queue unreceipted jobs under
the operator's authority.

If authority is gone, the worker rolls back the scientific transaction and ends the
attempt with `authority_revoked`. A planned destination reports
`upload_destination_unavailable` because its binding depends on the original intent.
An eligible retry records the actor who asked for the new attempt.

A stale claim writes no result even if a new worker uses the same worker name.
If the lease ran out, the worker rolls back the scientific transaction. It releases
the job using the lease failure and raises `LeaseLostError`. An undeclared generation
move also rolls back. The loop releases a claim that raises before it can end itself.

Raw and normalized inserts take a share lock on the generation. A concurrent
transaction cannot delete it until those inserts commit or roll back.

## Retry and terminal states

A failed attempt captures its failure before rollback and records it under the
claim's token. The shared job decides which outcome the generation reports.

- `app/core/attempt_policies.py` maps each failure code to its automatic and operator
  retry policy. An unclassified failure uses `ingestion_worker_failed`, which retries
  automatically. The worker logs that code as a defect.
- Retryable failures return the job to `queued` and keep the generation `pending`.
  The delay is `min(2^(attempt-1), 300)` seconds and the attempt limit is five.
  The generation records `failure_kind = 'transient'`.
- An exhausted or permanent failure ends the job and moves the generation to
  `dead_letter` with `failure_kind = 'exhausted'` or `'permanent'`. A current claim
  may record a permanent failure after its lease expires, before the reaper takes it.
- For a lapsed lease with attempts left, the reaper applies the same backoff and
  records `failure_kind = 'expired_lease'`. At the limit it ends the job with
  `lease_expired` and records `attempt_lease_expired` on the generation and upload
  if the attempt recorded no failure. The worker uses the same recovery rule when
  it releases a claim after its lease expires.
- Operator retry deletes the ended job and creates a fresh job with the same ID.
  It moves the generation to `pending`, clears the active failure and completion
  time, and marks the payload as an operator retry. A failed upload returns to
  `processing`. If its source already has a canonical generation, the retry runs
  as a reprocess and replaces that generation when it succeeds.

### Remap jobs

Remaps and reversals have one attempt and refuse operator retries. When the handler
fails inside its savepoint, it records the failed curation action and ends the job
with `remap_metric_reprocess_failed`. The generation records the action ID. A
database failure outside the savepoint rolls back the action. The worker attempts
an audit entry with key `<job-id>:<attempt>:failed`.

## Failure record and the upload status

- The generation keeps the code, diagnostic message, failing step, safe context,
  job ID and attempt. The record omits the file path and checksum.
- `app/services/ingestion_failure_messages.py` maps the code to the sentence a
  client sees. The worker records that sentence and the code on a `processing`
  upload. The upload remains `processing` when the worker retries automatically.
- A dead letter moves an open upload to `failed`. Reaping a lease that requeues
  the job leaves the upload alone. A completed upload keeps its status when a
  reprocess fails. A later successful attempt clears the recorded cause.
- A duplicate upload of a failed file returns the recorded cause as a warning.

## Replay and visibility

A generation becomes visible only when its attempt commits. A crash or a retry never
leaves half a generation or two copies of one.

- Raw rows, normalized rows, curated rows, channel rows, sample imports and assay results
  carry the job ID of their generation.
- Unique indexes per generation (`uq_measurements_raw_generation_row`,
  `uq_measurements_normalized_generation_raw`, `uq_measurements_generation_normalized`,
  `uq_measurement_channels_generation_chunk`, `uq_assay_results_generation_identity`)
  refuse a duplicate row of one generation.
- An attempt first deletes only the rows of its own generation (`_reset_generation`).
  A replay after a crash at any step thus starts clean.
- A source has at most one `pending` or `running` job. The partial unique index
  `uq_ingestion_jobs_active_source` enforces it.
- The workspace that the job records when the worker queues it never changes. The
  source, the run and every row the job writes must belong to that workspace.
- One transaction commits all the scientific rows, the job's completion, the canonical
  replacement and the data revision of one attempt. A heartbeat never commits
  scientific rows.
- A `completed` job stays in that status until a canonical replacement moves it to
  `superseded`.

A reprocess replaces the canonical generation of a source in that transaction:

- It deletes the raw, normalized, curated and channel rows of every other generation of
  the source (`_replace_canonical_generation`).
- For an assay source it also deletes the replaced assay results and sample imports of
  the other generations. That includes results of the source that carry no job ID.
  [Sample and assay correction replay](measurement-rw.md#samples-and-assay-results) governs
  corrected results.
- It never deletes a sample. It keeps each assay result that a person entered by hand.
- A time-series replacement keeps any legacy assay results and samples that came
  from that source.
- It moves each other job of the source in `completed`, `failed` or `dead_letter` to
  `superseded`. In the same statement it clears `error_message`, `error_detail`,
  and `failure_kind`. It leaves a job already `superseded` alone.
- It deletes the prior generation's scientific rows only after the new generation is
  ready to replace it. When the attempt fails or crashes, the former generation stays
  complete and visible.
- Before parsing, a time-series reprocess stages the deletion of unconfirmed, nonmanual
  mappings. Rollback restores those mappings if the attempt fails.
  See [Source values and the mapping on a channel row](measurement-rw.md#source-values-and-the-mapping-on-a-channel-row).
- It increases the data revision of the run once.
- If any corrected cell of an action is missing from the replacement, the worker
  reapplies none of that action's corrections for this source. The job reports the
  affected action IDs in a `curation_orphaned` warning. See [Orphans](measurement-rw.md#orphans).

The audit trail of the worker holds each event once:

- Worker and pipeline job audit entries use the key `<job-id>:<attempt>:<event>`.
  Claiming or reaping a lease does not write an entry. The audit writer first
  reserves the key in `audit_idempotency_keys`. A replay with the same key adds no entry.
- Audit entries are append-only. The database account of the application cannot update
  or delete one, and no retry deletes one.

## Empty generation

A time-series generation that curates no row never replaces data. An assay file with no
data row fails at parse.

- A time-series reprocess that curates zero rows fails with a permanent input error.
- That check runs before the canonical replacement, the replay of curations and the
  data revision change. The whole transaction rolls back.
- The rollback discards the staged rows and unconfirmed mapping deletes. Progress
  that committed in its own transaction survives. The worker then records the failure.
- The prior generation, its curations, its metric mappings, its upload and its data
  revision stay exactly as they were.
- A first time-series ingestion that parses no row, or normalizes none, ends `failed` in
  `_complete_job`. The worker then moves the job to `dead_letter`.
- A first ingestion that normalizes rows and curates none can complete without
  observations. An upload to a planned unit requires a scientific result.

Two codes name the cause:

- `no_columns_matched_metric_catalog`: the parser read rows, and none matched a metric.
  The detail names the step, `rows_parsed`, `rows_normalized`, the size of the metric
  catalog and the unmatched columns.
- `no_rows_parsed`: the parser found no measurements, or reprocess normalized rows
  but curated none. The detail names the step, `total_rows`, `rows_parsed` and the columns.

A file whose columns match no metric gets the first code. A file with valid
headers and only missing readings can get the second. A cell that the parser
cannot read fails with its own code ("Rejected parse values").

After an empty first ingestion:

- `demote_empty_ingestion_artifacts` moves a `processing` upload to `failed`.
- It moves a `completed` run to `draft` only if the run has no stored measurement
  channel or assay result. In the same transaction it sets `run_metadata.ingestion_incomplete`.
- The audit entry of each such move records `ingestion_incomplete` before and after,
  beside the status.

A job that completes ingestion on the same run can clear the flag. The job can
come from another source and can complete with zero curated rows.

- When the run is `draft`, the move to `completed` clears it.
- When the run is already `completed`, the attempt clears it with its own audit entry.
  That entry records the status that did not change and `ingestion_incomplete` from true
  to false.
- In any other status, such as `archived`, the flag stays and the worker logs a warning.
- A `PATCH` of the run status leaves the flag as it is.

<a name="stable-assay-generations-amendment-2026-09-05"></a>

## Assay generations

An assay source and a time-series source both reprocess.

- A source has one kind, `data_sources.source_kind`: `timeseries` or `assay`. The upload
  sets it, and a database trigger refuses any change to it.
- A reprocess reads the stored kind. For an assay source it parses the stored assay file
  with the stored interpretation.
- The operator command `python -m app.db.reprocess_uploads` reprocesses the time-series
  sources that have no channel row. It leaves out assay sources, because an assay
  source never has a channel row
  (`backend/tests/test_assay_reprocess_guard.py`).
- The kind is part of the interpretation fingerprint. Uploads that change the
  kind follow the interpretation conflict rule below.

A sample is one physical sample of a run:

- `sample_code` identifies a sample within its run (`uq_samples_run_code`).
- `sample_imports` links a sample to each assay generation that reports it. The
  database allows one row for each sample and ingestion job. New imports leave the
  legacy source and job fields on `samples` empty.
- Ingestion locks sample resolution on the run. It fills an absent name, time, timestamp
  or phase of an existing sample and attempts an audit entry of action `update`.
  See [Samples and assay results](measurement-rw.md#samples-and-assay-results) for
  the audit failure rule.
- When the timestamps match, ingestion keeps the stored elapsed hours even if the file
  supplies different hours. Other conflicting values fail the job with
  `assay_sample_metadata_conflict`. The detail names the row and the IDs of the sources
  that already report the sample, or "manual".
- See [Assay sample time](source-interpretation.md#run-origin-delivery-amendment-2026-09-03)
  for how ingestion reconciles timestamps and elapsed hours.

An assay generation writes one audit entry for the generation:

- Its action is `ingest` on target `ingestion_job`, with the key
  `<job-id>:<attempt>:assay_generation`.
- Its `after` holds `data_source_id`, `run_id`, `samples_created` and
  `assay_results_created`.
- The entry is required: when its insert fails, the generation fails and commits
  nothing. The samples and results that the generation creates have no entry each.
- A sample or an assay result that a person creates through the API writes one `create`
  entry on it.

An assay generation holds one result for each sample, analyte, and repeat identity:

- Two rows with the same identity fail the job with `assay_duplicate_result` before
  the attempt inserts new assay rows. The detail names both source rows.
  The rollback undoes any earlier cleanup.
- Repeat identity comes from the aliquot, injection, and repeat ordinal. A correction
  follows that identity when a replacement generation replays the result.
- The unique key `uq_assay_results_generation_identity` refuses a duplicate that the
  check misses.
- A replacement converts each result with the current units of the catalog.

## Upload, reprocess and retry requests

No HTTP handler runs scientific ingestion. Each request queues a job and answers
`202 Accepted` with the job, or answers from what is already stored.

An upload:

- accepts a file of at most 50 MiB, and refuses a larger one with
  `413 upload_too_large` before it queues anything;
- stores the file, the source, the run and the job, and commits them;
- answers `202` with their IDs and the status of the job;
- never presents queued work as finished, and never reports a row, column, time range or
  resolution count before the job completes;
- does not change the data revision of the run.

Before committing a planned-unit upload, the worker rechecks the planning
capability and the caller's credential. It fails with
`upload_destination_unavailable` if either check refuses the write. A completed
pipeline also fails with that code if it produced neither curated rows nor assay results.

A duplicate is an upload onto an existing run that has a source with the same checksum
and the same interpretation fingerprint. The same bytes under another interpretation
give `409 source_interpretation_conflict` if a prior source has no jobs or has
one outside `failed` and `dead_letter`. If every affected source has only failed
or dead-lettered jobs, the upload can create a new source. A duplicate:

- answers `202` for the active job of that source, if it has one, with
  `is_duplicate = true`;
- otherwise answers `200` with the stored result of the source and
  `is_duplicate = true`;
- with `force_reprocess`, answers `202` for a new reprocess job of that source, or for
  its active job.

If the duplicate lookup finds a matching fingerprint but the stored source kind
differs, the upload returns `409 source_kind_conflict`.

`POST /ingestions/{data_source_id}/reprocess` and `POST /ingestions/{job_id}/retry`:

- run on `run_scoped_command` as `ingestion.reprocess` and `ingestion.retry`;
- require the technician role, and no capability turns them off (`UNGATED_OPERATIONS`);
- answer `422 idempotency_key_invalid` for a supplied key outside the pattern,
  before any write. Reprocess requires `Idempotency-Key` and answers
  `422 idempotency_key_required` when it is absent. The runner generates a key
  for a retry that omits the header;
- answer `404 {"code": "not_found"}` and commit nothing when the caller loses membership
  during the request.

Each command commits its writes in one transaction:

- the generation and shared job writes, and any upload update on retry;
- one `command_receipts` row with `status_code` 202, `result_kind` `ingestion_job` and
  `result_id` the job;
- one strict audit entry on the job.

The audit entry of a retry is an `update` with the `status`, `current_step` and
`job_attempt` before and after. The audit entry of a reprocess is a `create`.

- A failure before commit, including a failed audit insert, rolls back all command
  writes. A failed retry leaves the existing job and upload in their pre-request state.
- A repeat with the same key replays a committed receipt if it acquires the command
  lock within budget. It answers `202` with `Command-Replayed: true` and the same
  `Command-Receipt-ID`. It queues nothing.
- If the wait for the lock exceeds the budget, the repeat answers `409 command_busy`
  with `Retry-After: 1`.
- The body of a repeat is the job as it now stands, read again through the workspace
  scope.
- The same key with another job or source is `409 idempotency_key_mismatch`.
- An unexpected failure while queueing rolls the command back and answers the generic
  `500`, without exception text.
- A failure to read the job after the commit answers the same `500`. The job and its
  receipt stay committed, and a repeat with the key replays them.

The conflicts of these commands:

- A reprocess of a source with an active job is `409 ingestion_already_active`, with the
  `job_id` of that job. The runner looks for a committed receipt first.
- A retry of a job whose source has another active job is the same `409`.
- The retry lookup locks only the job row. It rereads that row before checking
  whether retry is allowed.
- A retry of a job that is no longer retryable is `409 ingestion_not_retryable`. That
  includes a job that the worker claimed in the meantime. The worker's status, attempt
  and lease stay as they were.
- The unique index `uq_ingestion_jobs_active_source` enforces one active job. A write
  that violates it becomes `409 ingestion_already_active` after rollback.
  The runner logs and propagates other integrity errors.
- The `job_id` of that `409` is null when the winning job finished before the read that
  names it. The caller can then repeat the request at once.
- A write can wait on another transaction's job for the same source, or on a lock on the
  job or source row. It waits at most `COMMAND_LOCK_TIMEOUT_MS`, 5 seconds by default.
- It then answers `409 {"code": "command_busy"}` with `Retry-After: 1` and commits
  nothing.

## Job reads

`GET /ingestions/{job_id}` is the durable record of one job, in the caller's workspace.

- It returns the status, the current step, the public step details, the attempt and the
  times of the job.
- A job also returns its stored `result` when it has one, and null otherwise. A job
  that the worker completes has one. A job that the corpus loader runs has none. A
  `superseded` job keeps the one that it had.
- The `result` holds the data revision of the run, the rows, the columns, the time
  ranges, the resolution status, the skipped measurements and the warnings.
- A `failed` or `dead_letter` job returns `failure_kind`, `error_code`, the safe
  sentence for that code and `retry_allowed`. It never returns internal exception text.
- `retry_allowed` is true for a technician when the code allows operator retry and the
  job is not a remap job.

`GET /api/ingestions` lists the jobs of the workspace, newest first, at most 200 a page.

- `status` keeps the jobs in the given statuses.
- `origin` is `upload` or `curation`, and any other value is a `422`.
- A job is `curation` when its worker kind is `remap_metric` or `reverse_remap`, or when
  it records a curation action. Every other job is `upload`.
- `upload` thus includes a reprocess job and a job that a caller ran directly.
- `started_by_me=true` keeps the jobs that a command receipt of the caller names. The
  receipt has the caller's principal ID, the workspace of the job, and `result_kind`
  `ingestion_job` or `duplicate_ingestion_job`.
- That filter never matches on the display name in `actor`. A job that a caller ran
  directly has no receipt.
- Each list row carries the counts of that job's own generation, from its `parse`,
  `curate` and `assay_ingest` step details. Missing counts are null.
  Once a `curate` or `assay_ingest` step exists, `rows_processed` falls back to zero
  if the job has no usable count.
- A `superseded` job keeps its own counts. An assay job shows samples and assay results.
- An operator retry keeps the counts of the previous attempt until the next attempt
  starts its generation.

## Upload page polling

The upload page follows jobs it queues. On load it also follows up to 200
of the caller's pending or running upload-origin jobs in the current workspace.

- After an upload, the page polls `GET /ingestions/{job_id}`.
- With successful reads, the waits are one, two, four, and five seconds, then
  five seconds each. Failed reads back off to a 30-second cap and vary the delay
  even at that cap.
- It stops at a terminal status. Moving to the run stays an action of the person, after
  completion.
- A `401`, `403` or `404` stops automatic reads until the person retries.
- A `429` names the rate limit and uses the failure backoff.
- Ten consecutive failures also stop automatic reads. A manual retry resets the count.
- Focus, visibility and reconnect refresh active reads. A workspace change and an
  unmount cancel them.
- An unavailable status shows a warning with a retry button. The page keeps the last
  known progress, and a successful read removes the warning. The page disables
  the retry button during a read.

Recent uploads and Data Library poll their list while it contains a nonterminal
job. List reads use the same delays and failure limit. The status pollers own
these schedules. Recent uploads omits its warning when an upload tracker already
shows one.

## Rejected parse values

The plain CSV parser refuses malformed cells that contain readings or their
required times. See "Plain CSV reading" in `source-interpretation.md`.

- A cell refusal fails the job with the rule's code before the parse stores rows.
- For malformed reading values, malformed elapsed hours, `clock_restart` and
  `time_missing`, `error_detail` gives the `row`, zero-based data `row_index`,
  `column`, `field` and cell `value`. The header is row 1, and blank lines do not count.
- A file-level refusal gives context for its rule, such as the headers when the time
  column is missing.
- For a refusal by the timestamp parser, `error_detail` gives the `row`, `column`,
  trimmed `value` and `rule`. See
  [Timestamp interpretation](source-interpretation.md#timestamp-interpretation).
- A `clock_restart` refusal also names `previous_row` and `previous_value`. A
  `time_missing` refusal names the `value_column` of the reading.
- The public `time_missing` message names the row, time column and reading column.
  A `clock_restart` message gives the current and earlier time values. Messages
  that quote a cell include up to 60 characters of its text.

## Numeric cells

The time-series CSV parser and the assay CSV parser read a numeric cell through one rule
(`app/core/numeric_cells.py`). The corpus loader uses the same time-series parser. The
rule first removes the whitespace around the cell.

- A plain ASCII decimal with an optional sign and exponent is a number when it is
  finite. `1e3` is 1000. `1_000` and `1,5` are not numbers.
- A blank cell, and `NaN`, `NA`, `N/A`, `null`, `None` and the other pandas missing-value
  markers in any case, are missing.
- `inf`, `Infinity` and their signed forms in any case, and a decimal that overflows, are
  not finite.
- Anything else is not a number.

In a time-series file:

- A missing value cell gives no reading.
- A value cell that is not a number fails the job with `value_not_numeric`.
- A non-finite value cell or `Time (h)` cell fails the job with `non_finite_value`.
- A row whose time and value cells are both missing gives no reading. Neither does a
  column with no non-blank cell.

In an assay file:

- A `value`, `sample_time_hours`, `dilution_factor` or `sample_volume_ml` cell must be numeric unless
  the stored reader accepts a reporting bound for that result value. A blank
  optional cell is absent.
- A reader that accepts a bound such as `<0.1` stores the number and the censoring
  direction. See [Source interpretation](source-interpretation.md) for reader versions.
- The context of the refusal names the `row`, the `field`, the `value` and the `reason`:
  `missing`, `non_finite` or `not_numeric`.

The ambr250 adapter keeps the value rules of `source-interpretation.md` and shares only
the decimal rule.

A finite value can become too large for a binary64 float in the canonical unit. Example:
`1e308 g/L` for a metric whose canonical unit is `mg/L`.

- Such a value fails the job with `non_finite_value` on its first attempt, and the job
  stores nothing.
- That holds for a time-series channel from every reader and for an assay result from
  every assay reader.
- The context names an assay cell by `row`, `column` and the value read.
- It names a time-series reading by its `channel`, the text of its `time` cell and its
  `value`. The channel is the header of a wide table or the tag of a long table.
- It keeps the stored `row_index` and does not show it as a row, because each reader
  counts rows differently.
- Both contexts carry `field`, `unit` and `canonical_unit`.
- `POST /api/samples/{sample_id}/assay-results` refuses the same value with `422`. The
  detail holds `code` `non_finite_value`, `message`, `unit` and `canonical_unit`.

## Time-series normalization and quality

See [Dimensional compatibility](metric-identity.md#dimensional-compatibility)
for the normalization rule when a metric lacks a canonical unit.

Quality rules evaluate numeric readings within each acquisition, metric, unit
and time frame. A warning or error from a rule marks the affected row `suspect`.

## Corpus loader

The corpus loader (`db/corpus/loader.py`) loads synthetic runs in bulk. It runs the
scientific steps of an upload through the same pipeline, and it does not use the worker.

- It inserts the run, its events and its phases itself.
- It writes the time-series generation through `IngestionPipeline.run`.
- It writes the assay columns of an entry as an assay source of their own
  (`ingest_assay_upload`, `db/corpus/assays.py`). The source has its file in retained
  storage, and `IngestionPipeline.run_assay` ingests it.
- An assay column that reports no unit stays a time-series channel only, because an
  assay upload refuses a result without a unit.
- It moves the run from `draft` to `completed` through `publish_run_status`
  (`services/run_status_moves.py`), with the same audit entry as an upload.

The loader differs from the worker after the pipeline:

- The loader creates generations inline. They have no shared jobs, heartbeats or leases.
- The loader sets the status of each uploaded file itself (`loader.py` and `assays.py`).
  An assay upload becomes `completed` once `run_assay` returns.
- The loader does not call `_publish_terminal_result`. The job carries no `result`, and
  the upload carries no result summary in `upload_metadata`.
- The loader increases the data revision of the run once for each entry it creates.

## Crash and fault coverage

`backend/tests/test_ingestion_worker_fault_injection.py` interrupts a worker
during the real pipeline through `SIGKILL` and `pg_terminate_backend`.
Run it with `make ci-fault-injection`.

| Source kind | Barriers after production writes |
| --- | --- |
| Time series | intake, parse, normalize, validate, curate, completion audit, terminal result and run revision, job finish |
| Assay | sample import, assay results, completion audit, terminal result and run revision, job finish |
| Reprocess of either kind | canonical replacement |

A separate reader checks for partial rows before and after each interruption.
Recovery checks row counts, audit keys and a single run revision change. If the
worker stops after committing, the reaper leaves the successful job alone. If it
stops after a missing-file rollback, the next claim records `source_file_missing`.

## Stuck jobs and uploads

`make stuck-states` reports queued and running work under the shared job machine.
It reports a `pending` or inline `running` generation with no job after a lease's
length without a write. It also reports uploads still `processing` without an
active generation. A failed upload and a dead-lettered generation have no deadline.
See [Stuck states](../ops/stuck-states.md).
