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
| `pending`, `failed` | `running` | the worker, when it claims the job |
| `running` | `completed`, `failed` | the pipeline |
| `running` | `superseded` | the pipeline, when it skips an automatic job whose source already has a `completed` job |
| `running`, `failed` | `pending` | the worker, for an automatic retry |
| `running`, `failed` | `dead_letter` | the worker |
| `failed`, `dead_letter` | `pending` | an operator retry |
| `completed`, `failed`, `dead_letter` | `superseded` | the pipeline, at canonical replacement |

- `superseded` has no exit.
- A guard trigger on `ingestion_jobs` refuses any other pair when the status changes. An
  ORM assignment of an undeclared pair raises `MoveRefused` at once. The trigger does not
  judge a row that a migration wrote before the guard existed.
- The database refuses a status outside the six (`chk_ingestion_jobs_status`).
- `lease_owner`, `lease_token`, `lease_expires_at` and `heartbeat_at` hold values all
  together or none at all (`chk_ingestion_jobs_lease_fields_together`).
- A `completed`, `failed` or `dead_letter` job carries a `completed_at`
  (`chk_ingestion_jobs_terminal_completed_at`). A `superseded` job keeps the
  `completed_at` it had, because that is the time its generation finished.
- Only a `running` job carries a lease. The constraint trigger
  `trg_ingestion_jobs_lease_requires_running` checks this at commit, so a transaction can
  release a lease and change the status in two statements.
- A `running` job can carry no lease. The pipeline makes such a job when a caller runs
  it directly, as the corpus loader does. The reaper never sees it, because it has no
  expiry.

An uploaded file has its own status, and it follows its job. `UPLOADED_FILE` declares
these moves:

- from `processing` to `completed` or `failed`;
- from `failed` to `completed`, when a later attempt curates rows;
- from `failed` to `processing`, on an operator retry.

A `completed` upload never moves again. A guard trigger on `uploaded_files` and the ORM
refuse any other pair, as they do for a job.

## Claim and lease

A lease is the right of one attempt to work on one job until a deadline.

- The worker claims the oldest `pending` job whose `available_at` has passed, whose
  `terminal_failure` is false and that has attempts left. It selects the job
  with `FOR UPDATE SKIP LOCKED`, so two workers never claim the same job.
- The claim increases `job_attempt` and writes the owner, a new `lease_token`, the
  claim time, the heartbeat and the expiry. It also clears the failure fields of the
  previous attempt. The worker commits the claim before any scientific work starts.
- The claim writes `release` from the `IMAGE_TAG` of the process, or null outside a
  deployed container. The pipeline writes it on a job that it creates. No code decides
  anything from it.
- `lease_token` names one attempt. A restarted worker can reuse its old owner name, so
  each lease check matches the owner and the token together.
- A lease is live while the job is `running` and `lease_expires_at` is in the future.
  The ingestion lease lasts 60 seconds (`FAMILY_POLICIES` in `core/attempt_policies.py`).
- A heartbeat thread renews the lease every third of its length, in its own database
  session. It renews only a `running` job whose owner and token still match.
- When a renewal matches no row, the heartbeat thread logs an error and stops. It does
  not stop the scientific work; the next lease check does.
- When a renewal raises an exception, the worker process exits with
  `WORKER_FATAL_EXIT_CODE`.
- `LISTEN/NOTIFY` on `fermplot_ingestion_jobs` only shortens the wait for new work. The
  worker always polls as well, so a lost notification delays a job and never loses it.
- The worker compares every deadline with the database clock, `statement_timestamp()`.
  It writes every lease and job time from the database clock, `clock_timestamp()`. A
  worker host with a drifting clock thus neither reaps a live lease nor misses a lapsed
  one.
- A claim and a heartbeat each read the clock once and derive their related times from
  that one value. A progress write sets `updated_at` from `statement_timestamp()`.
- The audit entries of the pipeline carry the same times that the pipeline writes on the
  job (`backend/tests/test_ingestion_times_clock.py`).
- After a database error, the pipeline writes no completion time. The worker rolls back
  and then records the failure.

The reaper returns the job of an expired lease to the queue:

- `reap_expired_leases` takes `running` jobs whose lease expired, with
  `FOR UPDATE SKIP LOCKED`.
- It moves each one back to `pending` with the standard backoff and
  `failure_kind = 'expired_lease'`, and clears the lease. When the job has used its
  attempts, the reaper moves it to `dead_letter` with `attempt_lease_expired` instead.
- A leased attempt takes `FOR KEY SHARE` on its own job row as the first statement of its
  scientific transaction. That lock conflicts with the reaper's `FOR UPDATE`, so the
  reaper skips a job while its attempt still has an open transaction.
- A process that dies ends its transaction at once. A live but stuck process ends it at
  `idle_in_transaction_session_timeout`, 15 minutes, or at `statement_timeout`,
  30 minutes (`app/workers/engine.py`).
- A process that keeps sending short statements after its heartbeat stopped keeps the job
  until the process ends. The lease check still stops that attempt from publishing.

## Progress during an attempt

A person who watches an upload sees its current step change while the attempt works.

- The worker detaches the job row from the scientific session for a leased attempt.
- Each step writes `current_step`, `step_details` and `started_at` through a short
  session of its own (`AttemptProgress` in `services/attempt_lease.py`). That session
  checks the lease and has its own statement and lock timeouts.
- An observer sees the step, the heartbeat and the expiry change while the scientific
  transaction is open. The observer sees no raw, normalized or curated row of that
  attempt until it commits.
- After a crash the committed progress shows how far the attempt got. The process takes
  each staged scientific row with it.
- The attempt writes the whole job row once, in one statement just before its commit
  (`_write_attempt_state`). That statement checks owner and token, and it sets
  `lock_timeout` to `LEASE_WRITE_LOCK_TIMEOUT_MS`, 2 seconds.
- The final write of a completed attempt also requires a live lease. The final write of
  a failed attempt does not, because a lapsed lease that nobody reclaimed is still that
  attempt's to close.
- The final write moves the job through `fenced_job_move`, along a pair that
  `INGESTION_JOB` gives the deciding writer. The pipeline decides `completed` and
  `superseded`, and the worker decides `pending` and `dead_letter`.
- Any other move raises `MoveRefused` before the `UPDATE`. The job then keeps its lease
  until the reaper returns it.
- When the lease check of a progress write or of the final write matches no row, the
  write raises `LeaseLostError`. The whole attempt rolls back, and none of its
  scientific rows reaches the database.
- A job that a caller runs directly, with no lease, keeps its job row in the scientific
  session.
- The lineage triggers `fermplot_check_raw_measurement_lineage` and
  `fermplot_check_normalized_measurement_lineage` take `FOR KEY SHARE` on the job row.
  A heartbeat's `UPDATE` therefore does not wait for the scientific transaction.
- That lock still stops a delete of the job row during the insert. The trigger
  `trg_ingestion_jobs_immutable_source` refuses any change of `data_source_id`.

## Retry and terminal states

Each failure carries a stable code. The code alone decides the retry.
`app/core/attempt_policies.py` holds the one registry that turns a code into a
decision, and no code path classifies a failure by its exception class.

- An automatic retry returns the job to `pending` with `failure_kind = 'transient'`. It
  waits `min(2^(attempt-1), 300)` seconds, through `available_at`.
- A job has at most five attempts. Its own `max_attempts` can lower that ceiling and
  never raise it. A policy can also lower the ceiling below the family's five.
- `IngestionJob.attempts_exhausted` is the one test of the ceiling. The claim, the
  reaper, a recorded failure and `make stuck-states` all use it.
- An exhausted job moves to `dead_letter` with `failure_kind = 'exhausted'`.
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
| Every other declared code, such as the `csv_`, `assay_csv_`, `layout_`, `timestamp_`, `ambr_`, `bio_ht_` and `report_` codes, `no_rows_parsed`, `duplicate_timestamp`, `value_not_numeric`, `non_finite_value`, `assay_duplicate_result` and `assay_unit_incompatible` | no | no | The file is wrong. Only a new upload changes it. |
| `invalid_worker_payload`, `curation_failed`, `upload_destination_unavailable` | no | no | Each attempt reads the same queued payload and refuses it again. |
| `remap_metric_reprocess_failed` | no | no | A failed metric remap never applies later. |

- `ingestion_worker_failed` is the code of a failure that no step named. The worker logs
  a warning for it, because it marks a defect and not a refused file.
- The worker retries such a failure, because a restart or a connection fault often
  causes it. The ceiling ends a deterministic defect after five attempts.
- `test_failure_code_registry.py` scans the ingestion modules for failure codes. It
  fails when a code has no policy, and when the registry declares a code that nothing
  raises.
- Each code also has a sentence in `app/services/ingestion_failure_messages.py`. That
  sentence is all a client learns about a failure.

An operator retry restarts one terminal generation:

- It accepts a `failed` or `dead_letter` job whose code allows operator retry. It
  refuses a `remap_metric` or `reverse_remap` job, and any job that carries
  `remap_metric_reprocess_failed`.
- It sets the job to `pending`, resets `job_attempt` to 0, sets `available_at` to now
  and clears the failure fields and the lease. It keeps the workspace snapshot and the
  source.
- It marks the worker payload as an operator retry. The worker then runs the job even
  when its source already has a `completed` job.
- In that case an ingest or assay job runs as a reprocess. It replaces the canonical
  generation instead of adding a second one beside it.
- In the same transaction it returns a `failed` upload to `processing` and drops the
  recorded cause. A `completed` upload stays `completed`.

A metric remap or a remap reversal runs once:

- `enqueue_remap_metric_job` and `enqueue_reverse_remap_job` queue the job with
  `max_attempts = 1`. A failed attempt moves it to `dead_letter` with
  `remap_metric_reprocess_failed`, whatever the cause of the failure. When its only
  lease expires, the reaper moves it to `dead_letter` with `attempt_lease_expired`. An
  operator retry refuses both.
- A failure inside the remap handler's savepoint commits the failed curation action with
  the job. The job records the action ID as `curation_action_id`.
- A database error outside the savepoint rolls the attempt back. The worker then records
  the failure with the audit key `<job>:<attempt>:failed`.
- The curation action records the person who asked for the remap (`job.actor`), not the
  worker.
- The remap handler writes the `started_at` and `completed_at` of a failed remap job
  from the database clock. The job copy in its failed curation action holds those
  times. The worker then writes its own `completed_at` when it moves the job to
  `dead_letter`.
- `measurement-rw.md` holds the rules of the remap itself.

## Failure record and the upload status

Each failed attempt leaves one failure record on the job and, while the upload is
still open, on the upload.

- The pipeline records a step failure in memory only. The worker therefore reads the
  failure record from the job before it rolls the attempt back
  (`capture_failure_envelope` in `workers/failure_envelope.py`).
- The record holds the code, the public message, the failing step, the safe context of
  the failure, the job ID and the attempt. It never holds `file_path` or `checksum`.
- After the rollback the worker writes the record, the times and the retry decision in
  the final write of the attempt.
- `GET /ingestions/{job_id}` thus shows the code and step that the pipeline named, on
  either side of the rollback.

The worker writes the upload in the same transaction as the failure:

- It writes `ingestion_error` and `ingestion_error_code` into `upload_metadata` of an
  upload still in `processing`. It builds the sentence from the code, never from the
  exception text.
- The upload stays `processing` while the job returns to `pending`, because the queue
  still holds work for it.
- The upload becomes `failed` only when the job moves to `dead_letter`.
- The reaper writes nothing on an upload when it returns a job to the queue. When the
  reaper moves a job to `dead_letter`, it writes the same record as an attempt, with
  `attempt_lease_expired`.
- The worker never writes an upload that reads `completed`. A failed reprocess thus
  leaves the result of the prior generation in place.
- A later attempt that curates rows drops the recorded cause. It moves the upload to
  `completed`, from `failed` or from `processing`.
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

A reprocess replaces the canonical generation of a source in that transaction:

- It deletes the raw, normalized, curated and channel rows of every other generation of
  the source (`_replace_canonical_generation`).
- For an assay source it also deletes the assay results and sample imports of the other
  generations. That includes the assay results of the source that carry no job ID.
- It never deletes a sample. It keeps each assay result that a person entered by hand.
- A reprocess of a time-series source deletes no assay result. Old corpus loads attached
  synthetic assay results with no job ID to time-series sources.
- It moves each other job of the source in `completed`, `failed` or `dead_letter` to
  `superseded`. In the same statement it clears `error_message`, `error_detail`,
  `failure_kind` and `terminal_failure`. It leaves a job already `superseded` alone.
- It deletes nothing before the new generation is complete. When the attempt fails or
  crashes, the former generation stays complete and visible.
- It increases the data revision of the run once.

The audit trail of the worker holds each event once:

- Each event of the worker or the pipeline on a job writes an entry with the key
  `<job-id>:<attempt>:<event>`. The audit writer first reserves the key in
  `audit_idempotency_keys`. A key that is already there makes a replay write nothing
  new.
- Audit entries are append-only. The database account of the application cannot update
  or delete one, and no retry deletes one.

## Empty generation

A time-series generation that curates no row never replaces data. An assay reprocess
has no such check: it writes its assay results and sample imports, and then replaces the
prior generation.

- A time-series reprocess counts its curated rows before the replay lock
  (`_require_curated_generation`). With zero rows it raises a permanent input error.
- That check runs before the canonical replacement, the replay of curations and the
  data revision change. The whole transaction rolls back.
- The rollback takes the staged rows, the reprocess's delete of the unconfirmed metric
  mappings and the step writes with it. The worker commits only the failure on the job.
- The prior generation, its curations, its metric mappings, its upload and its data
  revision stay exactly as they were.
- A first time-series ingestion that parses no row, or normalizes none, ends `failed` in
  `_complete_job`. The worker then moves the job to `dead_letter`.
- A first ingestion that normalizes rows and curates none completes with no
  observation.

Two codes name the cause:

- `no_columns_matched_metric_catalog`: the parser read rows, and none matched a metric.
  The detail names the step, `rows_parsed`, `rows_normalized`, the size of the metric
  catalog and the unmatched columns.
- `no_rows_parsed`: the parser read no measurement. Each data row is blank or holds only
  missing cells. The detail names the step, `total_rows`, `rows_parsed` and the columns.

A file whose columns match no metric gets the first code. A file with only a header gets
the second. A cell that the parser cannot read fails the job with its own refusal code
("Rejected parse values"). A time-series reprocess that normalizes rows and curates none
also gets `no_rows_parsed`, with the true `rows_parsed` count.

After an empty first ingestion:

- `demote_empty_ingestion_artifacts` moves a `processing` upload to `failed`.
- When the run is `completed`, it moves the run to `draft`. In the same transaction it
  sets `run_metadata.ingestion_incomplete`.
- The audit entry of each such move records `ingestion_incomplete` before and after,
  beside the status.

A later attempt that curates rows for the same source clears the flag:

- When the run is `draft`, the move to `completed` clears it.
- When the run is already `completed`, the attempt clears it with its own audit entry.
  That entry records the status that did not change and `ingestion_incomplete` from true
  to false.
- In any other status, such as `archived`, the flag stays and the worker logs a warning.
- A `PATCH` of the run status leaves the flag as it is.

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
- An upload that matches a stored source of the run ("Requests") and names another kind
  is `409 source_kind_conflict`.

A sample is one physical sample of a run:

- `sample_code` identifies a sample within its run (`uq_samples_run_code`).
- `sample_imports` links a sample to each assay generation that reports it. The
  database allows one row for each sample and ingestion job. The source and job fields
  of `samples` record only the first import.
- Ingestion locks sample resolution on the run. It fills an absent name, time, timestamp
  or phase of an existing sample, with an audit entry of action `update` on the sample.
- A conflicting value fails the job with `assay_sample_metadata_conflict`. The detail
  names the row and the IDs of the sources that already report the sample, or "manual".
- A sample at the same absolute time stays the same sample after the time origin of the
  run moves. A reprocess keeps the stored elapsed hours of such a sample.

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

- Two rows for the same sample and analyte fail the job with `assay_duplicate_result`,
  before any write. The detail names both CSV row numbers.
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

A duplicate is an upload onto an existing run that has a source with the same checksum
and the same interpretation fingerprint. An upload of the same bytes with another
interpretation is `409 source_interpretation_conflict`. A duplicate:

- answers `202` for the active job of that source, if it has one, with
  `is_duplicate = true`;
- otherwise answers `200` with the stored result of the source and
  `is_duplicate = true`;
- with `force_reprocess`, answers `202` for a new reprocess job of that source, or for
  its active job.

`POST /ingestions/{data_source_id}/reprocess` and `POST /ingestions/{job_id}/retry`:

- run on `run_scoped_command` as `ingestion.reprocess` and `ingestion.retry`;
- require the technician role, and no capability turns them off (`UNGATED_OPERATIONS`);
- answer `422 idempotency_key_required` without an `Idempotency-Key`, and
  `422 idempotency_key_invalid` for a key outside the pattern, before any write;
- answer `404 {"code": "not_found"}` and commit nothing when the caller loses membership
  during the request.

Each command commits three rows in one transaction:

- the job write;
- one `command_receipts` row with `status_code` 202, `result_kind` `ingestion_job` and
  `result_id` the job;
- one strict audit entry on the job.

The audit entry of a retry is an `update` with the `status`, `current_step` and
`job_attempt` before and after. The audit entry of a reprocess is a `create`.

- A failure before the commit, the audit entry included, leaves none of the three rows.
- The wake-up `NOTIFY` fires only at the commit.
- A repeat with the same key answers `202` with `Command-Replayed: true` and the same
  `Command-Receipt-ID`. It queues nothing and sends no `NOTIFY`.
- That holds whether the first request already committed or is still running.
- The body of a repeat is the job as it now stands, read again through the workspace
  scope.
- The same key with another job or source is `409 idempotency_key_mismatch`.
- An unexpected failure while queueing rolls the command back and answers the generic
  `500`, without exception text.
- A failure to read the job after the commit answers the same `500`. The job and its
  receipt stay committed, and a repeat with the key replays them.

The conflicts of these commands:

- A reprocess of a source with an active job is `409 ingestion_already_active`, with the
  `job_id` of that job. A repeat of the key that queued that job replays it instead.
- A retry of a job whose source has another active job is the same `409`.
- A retry locks the job row, not its source, and reads it again before the retry rules.
- A retry of a job that is no longer retryable is `409 ingestion_not_retryable`. That
  includes a job that the worker claimed in the meantime. The worker's status, attempt
  and lease stay as they were.
- The unique index `uq_ingestion_jobs_active_source` enforces one active job. A losing
  insert becomes the same `409 ingestion_already_active`, after the runner's rollback.
- The `job_id` of that `409` is null when the winning job finished before the read that
  names it. The caller can then repeat the request at once.
- The command logs and raises any other integrity error.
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
- A `failed` or `dead_letter` job returns `error_code`, the safe sentence for that code,
  and `retry_allowed`. It never returns internal exception text.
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
  `curate` and `assay_ingest` step details. A count that the job did not record is
  null.
- A `superseded` job keeps its own counts. An assay job shows samples and assay results.
- An operator retry keeps the counts of the previous attempt until the next attempt
  starts its generation.

## Upload page polling

The upload page shows each job of the person until the job ends, also after a reload.

- After an upload, the page polls `GET /ingestions/{job_id}`. It waits 1 second at first,
  doubles the wait and stops at 5 seconds.
- It stops at a terminal status. Moving to the run stays an action of the person, after
  completion.
- On load the page reads
  `?origin=upload&started_by_me=true&status=pending&status=running&limit=200` once. It
  polls each job it finds the same way.
- Recent uploads and the Data Library poll their list on the same 1, 2, 4, 5-second steps
  while a listed job is not terminal (`use-ingestion-jobs.ts`).
- A failed status read waits with exponential backoff and jitter. The poller caps the
  upper limit of the wait at 30 seconds and then applies the jitter, so two waits at
  the cap differ.
- The poller owns its retries. The transport and the query library do not retry.
- A `401`, `403` or `404` stops automatic reads until the person retries.
- A `429` names the rate limit and uses the failure backoff.
- Ten failed reads in a row also stop automatic reads, on focus, visibility and
  reconnect too (`MAX_FAILED_STATUS_READS`).
- A manual retry resets the count and reads at once. The button stays disabled while a
  read runs.
- Focus, visibility and reconnect refresh active reads. A workspace change and an
  unmount cancel them.
- An unavailable status shows a warning with a retry button. The page keeps the last
  known progress, and a successful read removes the warning.
- The upload page hides the list's warning while its current upload already shows one.

## Rejected parse values

The parse step skips no cell. The plain CSV parser reads every cell or refuses the file
under "Plain CSV reading" in `source-interpretation.md`. The parse step detail thus has
no skip counters.

- A refusal fails the job before any row exists, as a permanent input failure with the
  code of the rule.
- `error_detail` names the `row` as a spreadsheet numbers it: the header is row 1, and
  blank lines do not count.
- It also names the zero-based `row_index` among data rows, the `column`, the `field`
  (`value`, `time_hours` or `timestamp`) and the cell `value` as written.
- A timestamp refusal names the `row`, the `column`, the trimmed `value` and the `rule`
  from "Timestamp interpretation" in `source-interpretation.md`.
- A `clock_restart` refusal also names `previous_row` and `previous_value`. A
  `time_missing` refusal names the `value_column` of the reading.
- The public message names the row, the column and the value, and the earlier value or
  the reading column where the refusal records one. It cuts the value at 60 characters.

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

- A `value`, `sample_time_hours` or `dilution_factor` cell that is not a number refuses
  the file. A blank optional cell is absent.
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

- Each pipeline call makes its own job with no lease, so no heartbeat, reaper or retry
  applies.
- The loader sets the status of each uploaded file itself (`loader.py` and `assays.py`).
  An assay upload becomes `completed` once `run_assay` returns.
- The loader does not call `_publish_terminal_result`. The job carries no `result`, and
  the upload carries no result summary in `upload_metadata`.
- The loader increases the data revision of the run once for each entry it creates.

## Crash proofs

Two test files prove the recovery rules.

`backend/tests/test_ingestion_worker_recovery.py` proves the worker alone. Its
`CrashPipeline` stands in for `IngestionPipeline` through the `pipeline_cls` argument.
It raises after raw, normalized, curated and audit writes (`crash_after`).

- After lease expiry and replay, each generation has one result at each stage.
- Each logical worker audit event appears once.

`backend/tests/test_ingestion_worker_fault_injection.py` stops a real worker process
while the production pipeline writes. Recovery runs through the production reaper and
retry. `make ci-fault-injection` runs it, and `make ci-integration` runs the same cases.

- A matrix kills first ingestions and reprocesses at each scientific step, by SIGKILL and
  by `pg_terminate_backend` on the scientific connection.
- The time-series steps are intake, parse, normalize (normalized rows and metric
  mappings), validate and curate.
- The assay steps are the sample import and the assay results.
- Both kinds also stop at the completion audit, at the result and data revision, and at
  the final job write. A reprocess also stops at the canonical replacement.
- A separate reader proves that the staged rows and mapping changes stay invisible
  before the commit and absent after the crash.
- The retry proves exact counts and values, stable sample IDs, unique audit keys and one
  increase of the data revision. The prior generation stays visible until the
  replacement.

Named cases of the same file:

- A kill after curate, before the commit, leaves nothing. The replay gives the exact row
  counts and one data revision increase.
- A kill at the canonical replacement leaves the prior generation complete and visible.
  The replay gives one completed generation, the prior one `superseded`.
- A kill after the replay of curations leaves the prior generation and its curations
  canonical. The retry gives one generation with the curations applied again.
- A kill of an empty reprocess after curate leaves the prior generation, its curations
  and the data revision. The retry ends in `dead_letter`.
- A kill during the rollback of a missing-file failure returns the job to the queue.
  The retry ends in `dead_letter` with `source_file_missing`, step `intake`, the
  pipeline's message and no server path.
- In that case the upload reads `failed` with that code in its metadata.
- A kill after the scientific commit and before the worker returns, for both kinds,
  leaves the job `completed`. Nobody reaps or publishes it again.
- Two workers race for one job, and the data revision increases once.
- A lease taken from a live worker before its final write fails the lease check. No
  canonical row and no data revision increase result.
- Another process sees the heartbeat advance while a worker holds an open scientific
  transaction.
- A heartbeat that raises stops the live ingestion.

## Stuck jobs and uploads

`make stuck-states` lists, read-only:

- a job past its deadline. It is `running` with a lease that expired over one lease
  length ago. Or it is `pending` for over one lease length after its `available_at`,
  with attempts left and no `terminal_failure`;
- a job whose owner is absent: `running` with no lease, or `pending` with
  `terminal_failure` or with no attempts left;
- an upload whose owner is absent: `processing` with no `pending` or `running` job for
  its source.

A `failed` upload and a `dead_letter` job wait for a person and have no deadline.
