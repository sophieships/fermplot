# Ingestion worker contract

The ingestion worker is the background process that ingests each uploaded file. It
reads the file of a source, stores the observations of a new generation and publishes
them. An ingestion job is the stored record of one generation: one row in
`ingestion_jobs` with its status, its attempts, its progress and its result. The job ID
is the generation ID. An attempt is one try of the worker to finish a job.

## Job statuses

An ingestion job has one of six statuses. `INGESTION_JOB` in `core/ingestion_status.py`
declares each move, and the worker, the pipeline and an operator retry make only these.

| From | To | Who makes the move |
| --- | --- | --- |
| `pending` | `running` | worker claim |
| `failed` | `running` | allowed by the declaration, though queue claims only take pending jobs |
| `running` | `completed`, `failed` | the pipeline |
| `running` | `superseded` | the pipeline, when it skips an automatic job whose source already has a `completed` job |
| `running`, `failed` | `pending` | the worker, for an automatic retry |
| `running`, `failed` | `dead_letter` | the worker |
| `failed`, `dead_letter` | `pending` | an operator retry |
| `completed`, `failed`, `dead_letter` | `superseded` | the pipeline, at canonical replacement |

- `superseded` has no exit.
- A database trigger and an ORM guard refuse other status moves.
- The database refuses a status outside the six (`chk_ingestion_jobs_status`).
- The lease owner, token, expiry and heartbeat must all be present or all be absent.
  At commit, the database checks that only a `running` job carries a lease.
- A `completed`, `failed` or `dead_letter` job carries a `completed_at`
  (`chk_ingestion_jobs_terminal_completed_at`). Canonical replacement preserves the
  older job's `completed_at`. When the pipeline skips a running duplicate, it
  records the time of that decision as `completed_at`.
- A `running` job can carry no lease. The pipeline makes such a job when a caller runs
  it directly, as the corpus loader does. The reaper never sees it, because it has no
  expiry.

An uploaded file has its own status. `UPLOADED_FILE` declares these moves:

- from `processing` to `completed` or `failed`;
- from `failed` to `completed`, when a later attempt curates rows;
- from `failed` to `processing`, on an operator retry.

A `completed` upload keeps that status. A guard trigger on `uploaded_files` and
the ORM refuse other moves, as they do for a job.

## Lease and claim

A lease is the right of one attempt to work on one job until a deadline.

- The worker claims the oldest unlocked `pending` job that is due, has attempts
  left and has `terminal_failure = false`.
- The claim increases `job_attempt` and writes the owner, a new `lease_token`, the
  claim time, the heartbeat and the expiry. It also clears the failure fields of the
  previous attempt. The worker commits the claim before any scientific work starts.
- A claim and a new direct pipeline job record `IMAGE_TAG` as the job's release.
  Without that setting, the release is null. The release records provenance.
  A worker can claim an eligible job that records another release.
- `lease_token` names one attempt. A restarted worker can reuse its old owner name, so
  each lease check matches the owner and the token together.
- A lease is live while the job is `running` and `lease_expires_at` is in the future.
  `INGESTION_WORKER_LEASE_SECONDS` sets the lease length. It defaults to 60 seconds.
- When a renewal raises an exception, the worker process exits with
  `WORKER_FATAL_EXIT_CODE`.
- `LISTEN/NOTIFY` on `fermplot_ingestion_jobs` only shortens the wait for new work. The
  worker always polls as well, so a lost notification delays a job and never loses it.
- The worker judges every lease deadline and writes every job time, `updated_at`
  included, by the database clock. A worker host's clock thus never decides a lease.
- The audit entries of the pipeline carry the same times that the pipeline writes on the
  job (`backend/tests/test_ingestion_times_clock.py`).

The reaper returns the job of an expired lease to the queue:

- `reap_expired_leases` takes `running` jobs whose lease expired.
- It moves each one back to `pending` with the standard backoff and
  `failure_kind = 'expired_lease'`, and clears the lease. When the job has used its
  attempts, the reaper moves it to `dead_letter` with `attempt_lease_expired` instead.
- The reaper skips a job while the scientific transaction holds a lock on its row.
- A stuck process holds its job until its transaction sits idle for 15 minutes or one
  statement runs for 30 minutes (`app/workers/engine.py`).
- A process that keeps sending short statements after its heartbeat stopped keeps the job
  until the process ends. The lease check still stops that attempt from publishing.

## Progress during an attempt

A person who watches an upload sees its current step change while the attempt works.

- An observer sees the step, the heartbeat and the expiry change while the scientific
  transaction is open. The observer sees no raw, normalized or curated row of that
  attempt until it commits.
- Each step writes `current_step`, `step_details` and `started_at`
  (`AttemptProgress` in `services/attempt_lease.py`).
- After a crash the committed progress shows how far the attempt got. The process takes
  each staged scientific row with it.
- The worker needs a live lease to publish a completed result. It can record a
  failed attempt after expiry while the job is still `running` under the same owner and token.
- Heartbeat and progress writes wait at most two seconds for a lock and at most
  five seconds for the statement. The final job write also uses the two-second lock limit.
- If the final outcome has no declared move for its writer, the worker rolls
  back. The job keeps its lease until the reaper can reclaim it.
- When the lease check of a progress write or of the final write matches no row, the
  write raises `LeaseLostError`. The whole attempt rolls back, and none of its
  scientific rows reaches the database.
- The database blocks deletion of a job until any transaction inserting its raw or
  normalized measurements ends. It refuses changes to the job's source.

## Retry and terminal states

Each failure carries a stable code. The pipeline or a coded exception can supply it.
`app/core/attempt_policies.py` selects the retry policy by code. Automatic retry also
depends on the attempt limit.

- An automatic retry returns the job to `pending` with `failure_kind = 'transient'`. It
  waits `min(2^(attempt-1), 300)` seconds, through `available_at`.
- An automatic sequence has at most five attempts. The claim and `make stuck-states`
  use the lower of that ceiling and the job's `max_attempts`.
- A recorded failure can lower that limit further through its code's policy. The
  reaper uses the policy for `attempt_lease_expired`.
  `IngestionJob.attempts_exhausted` applies those limits.
- If the policy permits automatic retry, exhaustion ends that sequence.
  An exhausted job moves to `dead_letter` with `failure_kind = 'exhausted'`.
- A code without automatic retry moves the job straight to `dead_letter` with
  `failure_kind = 'permanent'`. Each move to `dead_letter` sets `terminal_failure` and
  clears the lease.

| Codes | Automatic retry | Operator retry | Why |
| --- | --- | --- | --- |
| `source_read_failed`, `attempt_lease_expired`, `run_origin_changed`, `scientific_catalogue_changed`, `ingestion_worker_failed` | yes | yes | The next attempt can succeed with the same file: storage returns, another worker runs it, or it reads the current origin or catalog. |
| `source_file_missing`, `source_checksum_mismatch` | no | yes | The stored file is gone or differs from the upload. An operator restores it. |
| `no_columns_matched_metric_catalog`, `unknown_analyte`, `unknown_unit` | no | yes | A new metric, analyte, unit or alias lets the same file ingest. |
| `source_interpretation_unsupported`, `source_profile_rules_stale` | no | yes | A deployment with the stored parser, or current source profile rules, lets the same job succeed. |
| `assay_sample_metadata_conflict` | no | yes | The conflict is with a sample that another source or a person recorded. |
| `time_inconsistent` | no | yes | The sample's hours and timestamp disagree under the declared run origin. An operator can correct the origin. |
| `invalid_worker_payload`, `curation_failed`, `upload_destination_unavailable` | no | no | The command cannot proceed with the requested work. |
| `remap_metric_reprocess_failed` | no | no | A failed metric remap never applies later. |
| `assay_unit_incompatible` | no | no | A reported unit cannot convert through its unit tree or the analyte's species, or the catalog rejects the reported or canonical unit. |
| Other registered input codes, including `no_rows_parsed`, `duplicate_timestamp`, `value_not_numeric`, `non_finite_value` and `assay_duplicate_result` | no | no | The attempt refused the input. |

- `ingestion_worker_failed` is the code of a failure that no step named. The worker logs
  a warning for it, because it marks a defect and not a refused file.
- The worker retries such a failure, because a restart or a connection fault often
  causes it. The ceiling ends a deterministic defect after five attempts.
- Every failure code that a step raises has a policy in the registry.
- `app/services/ingestion_failure_messages.py` supplies the public failure sentence.
  The job read also includes structured failure fields.

An operator retry restarts one terminal generation:

- It accepts a `failed` or `dead_letter` job whose code allows operator retry. It
  refuses a `remap_metric` or `reverse_remap` job, and any job that carries
  `remap_metric_reprocess_failed`.
- It sets the job to `pending`, resets `job_attempt` to 0 and sets `available_at`
  to the database time. It clears the active failure and the lease. It keeps the
  last-error diagnostics until the next claim. The workspace snapshot and source stay
  the same.
- It marks the worker payload as an operator retry. The worker then runs the job even
  when its source already has a `completed` job.
- In that case an ingest or assay job runs as a reprocess. It replaces the canonical
  generation instead of adding a second one beside it.
- In the same transaction it returns a `failed` upload to `processing` and drops the
  recorded cause. A `completed` upload stays `completed`.

### Remap jobs

A metric remap or a remap reversal runs once:

- `enqueue_remap_metric_job` and `enqueue_reverse_remap_job` queue the job with
  `max_attempts = 1`. A failed attempt moves it to `dead_letter` with
  `remap_metric_reprocess_failed`, whatever the cause of the failure. When its only
  lease expires, the reaper moves it to `dead_letter` with `attempt_lease_expired`. An
  operator retry returns `409 ingestion_not_retryable` for either outcome. The job
  reports `retry_allowed: false`.
- A failure inside the remap handler's savepoint commits the failed curation action with
  the job. The job records the action ID as `curation_action_id`.
- A database error outside the savepoint rolls the attempt back. The worker then
  attempts the audit entry with key `<job>:<attempt>:failed`.
  If the insert fails and `AUDIT_STRICT` is false, the dead letter can still commit.
  See [Metric remap](measurement-rw.md#metric-remap) for the admission receipt and the
  job status that reports the failure.
- The curation action records the person who asked for the remap (`job.actor`), not the
  worker.

## Failure record and the upload status

Each failed attempt leaves one failure record on the job and, while the upload is
still open, on the upload.

- The job's failure record holds the code, diagnostic message, failing step, safe
  context, job ID and attempt. The context excludes `file_path` and `checksum`.
- After the rollback the worker writes the record, the times and the retry decision in
  the final write of the attempt.
- The job read exposes the failure code and the current step. The internal failure
  record keeps the failing step, which can differ from the current step.

The worker writes the upload in the same transaction as the failure:

- It writes `ingestion_error` and `ingestion_error_code` into `upload_metadata` of an
  upload still in `processing`. It builds the sentence from the code, never from the
  exception text.
- The upload stays `processing` while the job returns to `pending`, because the queue
  still holds work for it.
- A dead letter moves a `processing` upload to `failed`. The pipeline also
  makes that move when it demotes the artifacts of an empty first ingestion.
- The reaper writes nothing on an upload when it returns a job to the queue. On dead
  letter, it writes the same upload failure record as an attempt, with
  `attempt_lease_expired`.
- A failed attempt leaves a `completed` upload alone. A successful replacement can
  update its metadata while keeping its status.
- A later attempt that curates rows drops the recorded cause. It moves the upload to
  `completed`, from `failed` or from `processing`.
- A duplicate upload of a failed file returns the recorded cause as a warning.

If a worker crashes after rolling back a missing-file attempt, the reaper returns
the job to the queue if attempts remain. If the file is still missing on
retry, the worker dead-letters the job with `source_file_missing` at `intake`.
Its failure record carries the pipeline's message and omits the server path.
The upload reads `failed` with the same code in its metadata.
If the worker crashed on the final attempt, the reaper dead-letters the job with
`attempt_lease_expired`.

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
- For an assay source it also deletes the assay results and sample imports of the other
  generations. That includes the assay results of the source that carry no job ID.
- It never deletes a sample. It keeps each assay result that a person entered by hand.
- A time-series replacement keeps any legacy assay results and samples that came
  from that source.
- It moves each other job of the source in `completed`, `failed` or `dead_letter` to
  `superseded`. In the same statement it clears `error_message`, `error_detail`,
  `failure_kind` and `terminal_failure`. It leaves a job already `superseded` alone.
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

An assay generation holds one result for each sample and analyte:

- Two rows for the same sample and analyte fail the job with `assay_duplicate_result`
  before the attempt inserts new assay rows. The detail names both CSV row numbers.
  The rollback undoes any earlier cleanup.
- That holds even when the rows differ in method, preparation or dilution.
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

- the job write and any upload update on retry;
- one `command_receipts` row with `status_code` 202, `result_kind` `ingestion_job` and
  `result_id` the job;
- one strict audit entry on the job.

The audit entry of a retry is an `update` with the `status`, `current_step` and
`job_attempt` before and after. The audit entry of a reprocess is a `create`.
A new reprocess notifies the worker when the queue transaction commits.

- A failure before commit, including a failed audit insert, rolls back all command
  writes. A failed retry leaves the existing job and upload in their pre-request state.
- A repeat with the same key replays a committed receipt if it acquires the command
  lock within budget. It answers `202` with `Command-Replayed: true` and the same
  `Command-Receipt-ID`. It queues nothing and sends no `NOTIFY`.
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

- The loader creates jobs without leases. Those jobs have no worker heartbeat or
  lease recovery.
- The loader sets the status of each uploaded file itself (`loader.py` and `assays.py`).
  An assay upload becomes `completed` once `run_assay` returns.
- The loader does not call `_publish_terminal_result`. The job carries no `result`, and
  the upload carries no result summary in `upload_metadata`.
- The loader increases the data revision of the run once for each entry it creates.

## Stuck jobs and uploads

See [Stuck states](../ops/stuck-states.md) for the read-only report of overdue
jobs and uploads.

A `failed` upload and a `dead_letter` job wait for a person and have no deadline.
