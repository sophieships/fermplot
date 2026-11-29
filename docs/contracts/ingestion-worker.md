# Ingestion worker contract

Locked 2026-08-29. Amendments are append-only.

## Lease and claim

- A worker claims one eligible job with `FOR UPDATE SKIP LOCKED`, writes the
  lease owner, the release and timestamps, increments the attempt, and commits
  that claim before scientific processing starts. The release is the process's
  `IMAGE_TAG`, null outside a deployed container; an inline pipeline run records
  it on the job it creates. It is a label and decides nothing.
- A lease is active only while `status = 'running'` and `lease_expires_at` is
  in the future. The owner renews it through a separate database session so a
  heartbeat is visible while the scientific transaction remains uncommitted.
- One job has at most one active lease. A data source has at most one active
  ingestion or reprocess generation. Database constraints are the final
  enforcement for both invariants.
- `LISTEN/NOTIFY` is only a low-latency wake-up hint. Periodic polling is always
  enabled and is the correctness path when notifications are delayed or lost.
- The workspace identifier captured when the job is enqueued is immutable and
  must match the source, run, and every row written on every attempt.

## Retry and terminal states

- `available_at` gates claims. A transient infrastructure failure returns the
  job to `pending` with exponential backoff of `min(2^(attempt-1), 300)` seconds.
- Five attempts is the default ceiling. Exhaustion changes the job to
  `dead_letter`, records `failure_kind = 'exhausted'`, and clears the lease.
- Malformed files, invalid or incomplete worker payloads, missing workspace
  snapshots, and other deterministic input failures are permanent. They move
  directly to `dead_letter` with `failure_kind = 'permanent'` and are not
  automatically retried.
- An expired running lease is reclaimable. Reaping changes it back to `pending`
  (or to `dead_letter` if the ceiling is exhausted), records an expired-lease
  failure, applies the same backoff, and clears the old lease.
- Operator retry is explicit: it clears terminal failure details, resets the
  attempt counter, sets `available_at` to now, and resumes the same generation.
  The immutable workspace snapshot and source association are never replaced.

## Replay and visibility

- An ingestion job ID is the generation ID. Raw and normalized rows carry it;
  curated measurements, imported samples, and imported assay results carry it
  directly as well.
- A retry first removes only artifacts owned by its own incomplete generation.
  Deterministic generation-scoped uniqueness is enforced for raw, normalized,
  curated, sample, and assay-result identities, so replay after any step cannot
  duplicate rows.
- A reprocess generation never deletes or supersedes the prior canonical
  generation before the replacement transaction commits successfully. On
  success, the transaction removes the former canonical artifacts and marks
  prior jobs superseded; on failure or crash, the former generation remains the
  complete visible result.
- Heartbeats never commit scientific output. All raw, normalized, curated,
  completion, canonical replacement, and run-revision writes for one attempt
  commit atomically.
- Worker lifecycle audit events are append-only and use the deterministic key
  `<job-id>:<attempt>:<event>`. Database uniqueness makes replay idempotent;
  audit rows are never deleted to make a retry work.

## Crash boundary proof

Tests inject crashes after raw, normalized, curated, and audit writes. After
lease expiry and replay, each generation must have exactly one result at every
stage, the canonical generation must be complete, and logical worker audit events
must appear once.

## Asynchronous upload and polling amendment (2026-08-29)

- Creating an upload persists the bounded file, source, run, and ingestion job,
  commits that queue state, and returns `202 Accepted`. The response identifies
  those resources and reports the durable job status; it never presents queued
  work as completed or fabricates row, column, time-range, or resolution counts.
- A non-forced upload whose content already has a completed canonical result
  returns `200 OK` with that terminal result and `is_duplicate = true`. When the
  same source already has an active generation, upload returns `202 Accepted`
  for that existing job instead of creating a second generation. A forced
  duplicate returns `202 Accepted` for a new reprocess generation, or for the
  existing active generation when one is already present.
- `POST /ingestions/{source_id}/reprocess` returns `202 Accepted` for a newly
  queued generation. A direct reprocess request while that source already has
  an active generation fails with `409 ingestion_already_active` and identifies
  the active job, so API clients cannot mistake a prior request for a new one.
- Upload and reprocess HTTP handlers never execute scientific ingestion. Queue
  creation does not advance a run revision. The worker commits scientific
  output, the completed job, its terminal result, and the run revision in one
  transaction, preserving the revision visibility boundary.
- `GET /ingestions/{job_id}` is the durable progress and recovery resource. In
  addition to lifecycle timestamps and the current step, a completed response
  includes the run revision plus the row, column, time-range, resolution,
  skipped-measurement, and warning fields used by the upload success summary.
  A terminal failure exposes a safe user-facing cause and whether an authorized
  retry is currently allowed; internal exception text is not part of the public
  payload.
- An authorized technician may retry a retryable terminal failure. Retry resumes
  the same generation and immutable workspace snapshot, returns `202 Accepted`,
  and follows the operator-retry rules above. Completed and superseded jobs are
  not retryable.
- The upload client polls the workspace-scoped job resource with bounded
  exponential backoff, beginning at one second and capped at five seconds. It
  may refresh immediately after reconnect or refocus, aborts outstanding work on
  navigation, unmount, or workspace change, and stops permanently at a terminal
  state. Polling is the first delivery mechanism; this contract does not require
  SSE.
- Queued and running uploads remain on the upload page with truthful progress.
  Navigation to the run happens only after completion and remains a user action;
  refresh or navigation cannot lose or create a job because Recent uploads and
  the Data Library rediscover the same durable job resource.

This amendment is a breaking response transition for clients that treated a
successful upload or reprocess request as a synchronous `201 Created` result.
Such clients must accept `202`, retain the returned job identity, and poll until
a terminal state before consuming result counts or the new run revision.

## Scope corrections (2026-08-30)

Three statements above assure properties that the implementation and its tests
do not currently establish. Each correction below supersedes the assurance it
names, states what **is** guaranteed today, and names the issue tracking the
gap. When a fix is merged, this contract is amended again rather than edited.

### Heartbeat visibility during the scientific transaction

"Lease and claim" says the owner renews the lease through a separate database
session "so a heartbeat is visible while the scientific transaction remains
uncommitted". The separate session is real — `heartbeat` in
`app/workers/ingestion.py` opens one through `_heartbeat_session_factory` — but
the independent visibility it is supposed to provide does not follow.

The renewal in `heartbeat` updates the `ingestion_jobs` row identified by
`job_id`. The scientific transaction repeatedly updates that same row and holds
its lock: every `_step_*` method of `IngestionPipeline` in
`app/services/ingestion_pipeline.py` flushes `job.current_step`, and
`_complete_job` writes the completion, all inside the single transaction that the
worker commits only after `_publish_terminal_result`. PostgreSQL
holds a row lock from an uncommitted `UPDATE` until commit or rollback, so the
heartbeat's `UPDATE` blocks behind the scientific transaction instead of
committing beside it. During a long pipeline run the lease is therefore **not**
being renewed independently.

What is guaranteed: the renewal uses a genuinely separate session and
transaction, so it never commits scientific output, and heartbeats that do
commit advance `heartbeat_at` and `lease_expires_at` only while this worker
still owns a `running` lease. Independent heartbeat visibility while the science
transaction is open is a **target**, not a current property; it is tracked by
`#639`, together with the missing lease-token fence on publication.

### Crash boundary proof

"Crash boundary proof" says tests inject crashes after raw, normalized, curated,
and audit writes. They do, but not into production writes. The crashes are
injected into a substitute pipeline defined inside the test itself:
`backend/tests/test_ingestion_worker_recovery.py` parametrizes the four
boundaries (`crash_after`), and its `CrashPipeline` class performs its own
`MeasurementRaw`, `MeasurementNormalized`, `Measurement`, and audit writes and
raises between them. It reaches the worker through the `pipeline_cls`
constructor argument of the worker, replacing the production default
`IngestionPipeline`.

What is guaranteed: the **worker's** claim, lease-expiry, reap, replay, and
generation-scoped cleanup behavior is proven at all four boundaries, as is the
one-result-per-stage and one-logical-audit-event outcome after replay — against a pipeline that writes the same row shapes. What is
**not** proven is that the production pipeline's own write ordering, flushes,
and savepoints survive a crash at those boundaries, because production writes
are never the code that crashes. Fault injection into production writes is
tracked by `#651`.

### Recent uploads, rediscovery, and truthful progress

The asynchronous upload amendment says refresh or navigation cannot lose a job
"because Recent uploads and the Data Library rediscover the same durable job
resource", alongside queued and running uploads remaining on the upload page
"with truthful progress". Rediscovery is narrower than those sentences imply.

The bounded exponential-backoff poll of `GET /ingestions/{job_id}` lives in
`frontend/src/features/upload/components/file-upload.tsx` and is gated on the
in-memory `acceptedUpload` state set by that component's own upload call.
Nothing persists it, so a full browser refresh clears it and the effect returns
early. Recent uploads (`frontend/src/features/upload/upload-view.tsx`) and the
Data Library (`frontend/src/features/data-library/hooks/use-ingestion-jobs.ts`)
each issue a single `GET /ingestions` list read with no `refetchInterval`, under
query defaults of a five-minute `staleTime` and `refetchOnWindowFocus: false`
(`frontend/src/lib/query-client.ts`).

What is guaranteed: the job is durable and is never lost — after a refresh both
surfaces re-read the same server-side resource and show that job's status as
persisted at the moment of the read, and no queued work is presented as
completed. What is **not** guaranteed is live progress after a refresh: the
per-job poll does not resume, so a running job's row stays at its snapshot value
until something refetches. Resumed polling after a full refresh is tracked by
`#654`.

## Source kind and the assay reprocess refusal (2026-08-30)

A data source carries an immutable kind, `data_sources.source_kind`, set from the
upload's `file_kind` when the source is created: `timeseries` or `assay`. It is
the discriminator reprocess dispatches on. Sources that predate the column were
backfilled from the linked upload's `file_kind` metadata
(`backend/alembic/versions/0007_add_data_source_kind.py`).

Reprocess runs the time-series pipeline. Running it on an assay source parsed
zero rows, reported success, and superseded the generation that owns the samples
and assay results, so the data left the product while every status said the job
had worked (#644). Until reprocess can run the assay pipeline, every entry point
refuses an assay source with one code, `assay_reprocess_unsupported`:

- `POST /ingestions/{data_source_id}/reprocess` returns `409` with that code,
  ahead of the active-job check, so no reprocess generation is created for an
  assay source in any queue state.
- A forced duplicate upload onto an assay source returns the same `409` before
  any job is created or upload state is written.
- A `reprocess` job whose source is an assay source — one queued before these
  refusals existed, or through any other caller — fails permanently and
  dead-letters with that code, without invoking the pipeline. The prior
  generation, its jobs, and its rows are untouched.
- `IngestionPipeline.reprocess` raises the same refusal, so no future caller can
  lose the data by forgetting to check first.
- The operator sweep (`app.db.reprocess_uploads`) selects on having no
  channel rows, which is an assay source's healthy state; it excludes assay
  sources rather than treating every one of them as damaged.

Re-uploading the file is the supported way to replace an assay source's results.
Reprocessing an assay source through the assay parser, with assay-scoped staging
that preserves the prior generation until the replacement commits, is still
tracked by `#644`.

## Production fault-injection proof amendment (2026-08-31)

The "Crash boundary proof" scope correction above described the worker-only
substitute-pipeline coverage that existed at the time. A separate PostgreSQL
suite, `backend/tests/test_ingestion_worker_fault_injection.py`, now kills a
real worker process while the production `IngestionPipeline` is writing, then
recovers through the production lease reaper and retry path. The dedicated
command is `make ci-fault-injection`; the same marked cases run in
`make ci-integration`.

Exactly four crash barriers exist. Each names the write that is pending or
durable when the process dies. The pipeline's other steps (intake, parse,
normalize, validate, audit, terminal publication, run-revision bump) run on
the way to a barrier or during replay, but none of them is itself a proven
crash boundary.

- **After curate** (initial ingest; `_step_curate` has returned, nothing is
  committed): the attempt's raw, normalized, and curated rows roll back with
  the process. Replay produces the exact row counts, the job reaches
  `completed`, and the run revision advances exactly once.
- **At canonical replacement** (reprocess; `_replace_canonical_generation` has
  returned, before `_complete_job` and `_publish_terminal_result`, nothing is
  committed): the prior generation's deletes and its supersede update roll
  back with the process, so the prior generation stays complete and visible
  and the run revision is unchanged. Replay converges to one completed
  generation with the prior one superseded and one revision increment. This
  is the pre-publication crash production can actually reach.
- **At a synthetic staging commit** (reprocess; the harness commits after
  `_step_curate`): both generations are durable when the process dies, and
  replay still converges to one canonical generation. The commit belongs to
  the harness, not to production: production keeps one scientific transaction
  per attempt, and this case stands in for the staging-then-publish split the
  worker redesign is designing.
- **During rollback** (initial ingest of a missing file; killed after the
  worker's rollback and before the failure is persisted): the reaper returns
  the attempt to the queue and the retry dead-letters permanently. This case
  is a strict expected failure linked to `#650`. The retry's dead letter
  currently carries the generic worker snapshot (`ingestion_worker_failed`,
  step `claimed`) and leaves the upload in `processing`, instead of the
  pipeline's `source_file_missing` envelope, failing step, and failed upload.
  Those fields are not claimed as a present guarantee until that expected
  failure is removed.

A two-process race proves `FOR UPDATE SKIP LOCKED` gives one worker the job and
one generation is published.

Not covered: assay ingest at any barrier, and faults that terminate the
worker's database connection rather than its process (`#651`'s second
Done-when bullet). Only process termination is exercised.

## Correction replay crash barrier amendment (2026-09-03)

The production fault-injection suite has exactly five crash barriers. In
addition to the four barriers recorded above, it kills a reprocess after
`_replay_curation_actions` returns and before the science transaction commits.
The prior generation and its corrections remain canonical after the crash; the
lease reaper's retry replaces it with one replayed generation and advances the
run revision exactly once.

## Empty replacement amendment (2026-09-04)

Canonical replacement, correction replay and terminal publication happen only for
a staged generation that holds at least one curated row. Emptiness is decided on
that count, not on the parse or normalize counters, so every zero-row shape is
covered: a file whose columns match no metric, a header-only file, a file whose
values are all non-numeric, and a file whose times are all unparseable.

An empty staged generation fails the attempt as a coded permanent input error
raised before the replay lock, the canonical replacement and the run-revision
bump. The whole science transaction rolls back with it — the staged raw,
normalized and curated rows, the reprocess's delete of the source's unconfirmed
metric mappings, and the step writes — and the worker commits only the failure on
the job row. The prior generation, its corrections, its metric mappings, its
uploaded-file record and its `data_revision` are exactly as they were, and no
row of the failed attempt reaches the database.

Two stable codes carry the cause across the rollback boundary:

- `no_columns_matched_metric_catalog` — rows were parsed but none normalized. The
  detail names the step, `rows_parsed`, `rows_normalized`, the metric catalog
  size and the unresolved columns.
- `no_rows_parsed` — no measurement rows were parsed at all: every data row is blank
  or holds only missing cells. The detail names the step, `total_rows`,
  `rows_parsed` and the file's original columns.

Both are deterministic input failures, so the job is `dead_letter` with
`failure_kind = 'permanent'` and is not retried automatically.

Before this, replacement and correction replay ran ahead of an empty check that
`_complete_job` applied afterwards, so a zero-row re-upload destroyed the prior
generation, its corrections and its `data_revision` and then failed the job
(#706). Initial ingestion is a different case and is unchanged: it has no prior
generation to lose. It fails a `no_columns_matched_metric_catalog` file in
`_complete_job` rather than raising, and it still completes the other empty
shapes with no data; #713 tracks that.

The production fault-injection suite still has exactly five crash barriers. The
case added for this rule kills an empty reprocess at the existing after-curate
barrier — the canonical-replacement barrier is unreachable for an empty
generation, which is the property under test — and proves the prior generation,
its corrections and the run revision survive both the crash and the retry that
dead-letters the empty attempt.

## Attempt lease fence and independent progress amendment (2026-09-04)

This amendment supersedes the "Heartbeat visibility during the scientific
transaction" scope correction of 2026-08-30, the crash-barrier list in the
"Production fault-injection proof amendment" of 2026-08-31, and the crash-barrier
count in both the "Correction replay crash barrier amendment" of 2026-09-03 and the
"Empty replacement amendment" of 2026-09-04. Those earlier texts stay where they are and
describe what was true then; the property the first called a target is now
delivered and proven (#639).

### The attempt token

`ingestion_jobs.lease_token` identifies one attempt, not one worker. A worker
restarted under its old identity shares `lease_owner` with the attempt it lost,
so ownership alone cannot tell a live attempt from a stale one. The claim mints a
token, and every heartbeat, every progress write and the terminal publication
match owner and token together, so the fence does not depend on how worker
identities are assigned. A fenced write that matches no row means the
attempt no longer owns the job; it raises and the attempt publishes nothing.

Publication additionally requires the lease to be unexpired. Recording a failure
does not: an expired lease nobody has reclaimed is still that attempt's to close
out.

### Progress commits beside the scientific transaction

A queue attempt detaches its job row from the scientific session. Its step,
step details and start time commit through short-lived fenced sessions bounded by
their own statement and lock timeouts, and the whole lifecycle row is written
once, in one fenced statement immediately before the commit, so the job row's
write lock is held from that statement to commit rather than for the whole
attempt. That last statement carries the lease writes' lock timeout too: it runs
on the scientific session, which otherwise has no lock bound at all, and a
publication that waited longer than the lease would be publishing a job somebody
else owns.

Observers therefore see `current_step`, `step_details`, `heartbeat_at` and
`lease_expires_at` advance while the attempt's scientific transaction is still
open, and none of that attempt's raw, normalized or curated rows. After a crash
the committed progress survives and shows how far the attempt got, while every
scientific row it staged is gone with the process. Progress is not a claim about
data: only the attempt's terminal publication makes rows visible.

An attempt run without a lease — `IngestionPipeline` driven directly, as the
corpus loader drives it — keeps writing its job row through the scientific
session, unchanged.

### A lost lease stops the attempt at its next fenced write

The heartbeat thread stops renewing and logs once when its renewal matches no
row. It does not interrupt the scientific thread. The durable signal is the next
fenced write: the following step's progress write, or the publication itself,
raises and the whole attempt rolls back. Nothing between those points can commit
scientific output, because publication is fenced too.

### Lineage triggers key-share the job row

`fermplot_check_raw_measurement_lineage` and
`fermplot_check_normalized_measurement_lineage` take `FOR KEY SHARE` on the job
row rather than `FOR SHARE`. `FOR SHARE` conflicts with the plain `UPDATE` a
heartbeat or a progress write issues, so before this every measurement insert
pinned the job row for the rest of the scientific transaction and no separate
session could write it.

What the weaker lock still guarantees: the job row cannot be deleted while the
insert is uncommitted, and its `data_source_id` cannot change at all, because
`trg_ingestion_jobs_immutable_source` refuses that outright.

### The reaper cannot reassign a live attempt

A leased attempt takes `FOR KEY SHARE` on its own job row as the first statement
of its scientific transaction, so it does not depend on the lineage triggers to
create that lock at the first measurement insert. `reap_expired_leases` selects
`FOR UPDATE SKIP LOCKED`, which conflicts with `FOR KEY SHARE`. A job whose
attempt still has an open transaction is therefore skipped by the reaper however
stale its lease looks, and no second worker can claim it, because it is still
`running` rather than `pending`. Reassignment happens only once that transaction
ends. The fence is what makes reassignment safe whenever it does happen.

What bounds that wait is the attempt's transaction, not its lease. A process that
dies ends its transaction immediately. A process that is alive but stuck ends it
at one of the two worker timeouts and no sooner:
`idle_in_transaction_session_timeout`, 15 minutes, and `statement_timeout`,
30 minutes (`app/workers/engine.py`). A process that keeps looping over short
statements while its heartbeat has stopped renewing is bounded by neither: its
lease expires, every reaper pass skips it, and the job stays assigned to it until
its process ends. Ownership stays safe throughout, because the fence stops any
attempt that lost its lease from publishing; liveness in that case is not the
reaper's to restore.

### Lifecycle rules in the schema

`ingestion_jobs` now enforces, against direct SQL as well as through the ORM
(#659):

- `status` is one of pending, running, completed, failed, superseded,
  dead_letter.
- `lease_owner`, `lease_token`, `lease_expires_at` and `heartbeat_at` are set
  together or not at all.
- completed, failed and dead_letter carry a `completed_at`.
- Only a running job carries a lease. This one is a `DEFERRABLE INITIALLY
  DEFERRED` constraint trigger rather than a check constraint, so the rule holds
  of what a transaction commits, not of each statement inside it.

Two rules this contract implies are deliberately not enforced:

- A running job is **not** required to carry a lease. An inline pipeline run
  creates a running job with no lease and no expiry, and that absent expiry is
  what keeps it invisible to the reaper.
- `superseded` is **not** required to carry a `completed_at`. Canonical
  replacement supersedes a prior generation without touching its `completed_at`,
  and writing one now would replace the time that generation actually finished.

### Fault-injection coverage

The production fault-injection suite has **four** crash barriers, not five. The
"at a synthetic staging commit" case is gone: it committed the attempt's
scientific transaction mid-attempt, which production does not do, and it stood in
for a staging-then-publish split that this design does not build. What this
design commits mid-attempt is the job row's progress, and the after-curate
barrier already proves that survives a kill while the staged rows do not. The
remaining barriers are after curate, at canonical replacement, after correction
replay, and during rollback.

Besides the two-process race, the suite runs two non-crash faults: a lease
stolen from a live worker process before publication, which must fail the fence
and leave no canonical rows and no revision increment; and a heartbeat observed
advancing from another process while a worker holds an uncommitted scientific
transaction. The race itself now proves exactly one publication, not only one
owner: the run's data revision advances exactly once.

## Failure envelope and retry policy amendment (2026-09-05)

This amendment supersedes two earlier texts. Both stay where they are and describe
what was true then.

- The third bullet of "Retry and terminal states" — "Malformed files, invalid or
  incomplete worker payloads, missing workspace snapshots, and other deterministic
  input failures are permanent" — named the failures by kind and left the worker to
  recognise them by Python exception class. Permanence is now declared per stable
  failure code, in one registry, and the code decides (#661).
- The "During rollback" bullet of the "Production fault-injection proof amendment"
  of 2026-08-31 recorded that the retry's dead letter carried the generic worker
  snapshot and left the upload in `processing`, and withheld the envelope fields as
  a guarantee. They are guarantees now (#650).

### The failure envelope

An attempt captures a sanitized failure envelope from the in-memory job before it
rolls back, because the pipeline records a step failure with `flush()` alone and the
rollback that discards the attempt's scientific rows discards that record with them.
The envelope carries the stable code, the public message, the failing step, the
failure's safe context, and the job id and attempt that correlate it. Server
filesystem paths and stored checksums are not in it.

After the rollback, the attempt writes the envelope, its lifecycle timestamps and
the retry behaviour its failure code selects, in the one fenced statement it already
issued immediately before its commit. A terminal failure therefore reports through
`GET /ingestions/{job_id}` the same code and failing step the pipeline named,
whichever side of the rollback boundary it came from. `ingestion_worker_failed`
appears only when nothing named the failure, and the worker logs a warning when it
does, because an unnamed failure is a defect rather than a rejected file.

A claim clears the previous attempt's `error_message` and `error_detail`, so the
envelope can only read state the current attempt wrote. Without that, an attempt
that failed before the pipeline reached its first step reported the previous
attempt's code, and therefore the previous attempt's retry policy.

### The registry

`app/core/attempt_policies.py` is the single place that turns a failure code into a
decision. Nothing classifies a failure by exception class. Each policy declares
automatic retry, operator retry, the attempt ceiling and the backoff cap; automatic
retry keeps the standard `min(2^(attempt-1), 300)` seconds of backoff and the
five-attempt ceiling.

| Code | Automatic | Operator | Why |
| --- | --- | --- | --- |
| `source_read_failed` | yes | yes | The stored file could not be read now; storage may be back on the next attempt. |
| `source_file_missing` | no | yes | The stored file is not there. Retrying reads the same absence; restoring it is an operator action. |
| `source_checksum_mismatch` | no | yes | The stored file is not the file that was uploaded. Retrying reads the same bytes; restoring the file is an operator action. |
| `no_columns_matched_metric_catalog` | no | yes | Seeding the metric catalog makes the same bytes normalize. |
| `unknown_analyte` | no | yes | Adding the analyte makes the same bytes ingest. |
| `unknown_unit` | no | yes | Adding the unit or an alias makes the same bytes ingest. |
| `source_interpretation_unsupported` | no | yes | A deployment carrying the stored parser profile makes the same job succeed. |
| `assay_csv_invalid`, `assay_csv_encoding_invalid`, `assay_header_empty`, `assay_header_duplicate` | no | no | The assay file is wrong; only a new upload changes it. |
| `time_inconsistent` | no | yes | An assay sample's hours and timestamp disagree on the run's declared origin; declaring the right origin makes the same bytes ingest. |
| `csv_parse_invalid`, `no_rows_parsed`, `duplicate_timestamp` | no | no | The time-series file is wrong; only a new upload changes it. |
| `non_finite_value` | no | no | A value cell is not finite, or is too large for a float in its canonical unit; the same bytes fail on every attempt. |
| `assay_unit_incompatible` | no | no | A row reports a unit outside its analyte's dimension. |
| `timestamp_format_invalid`, `timestamp_locale_ambiguous`, `timestamp_timezone_required`, `timestamp_nonexistent_local_time`, `timestamp_ambiguous_local_time` | no | no | The file's timestamps do not satisfy the strict policy the job was queued under. |
| `layout_block_absent`, `layout_block_repeated`, `layout_block_undeclared`, `layout_bound_exceeded`, `layout_elapsed_hms_invalid`, `layout_header_cell_unnamed`, `layout_header_not_found`, `layout_header_repeated`, `layout_identifier_changed`, `layout_series_key_missing`, `layout_several_series`, `layout_tag_missing`, `layout_unit_changed`, `layout_unread_text_absent` | no | no | The file does not match the layout profile it was queued under; only a new upload changes it. |
| `invalid_worker_payload`, `curation_failed` | no | no | The queued work is one this worker refuses on every attempt. |
| `attempt_lease_expired` | yes | yes | The worker running the attempt stopped; another can run it. |
| `run_origin_changed` | yes | yes | The run's origin moved while the file was parsed; the next attempt parses against the current origin. |
| `remap_metric_reprocess_failed` | yes | yes | A remap's own reprocess failed, and the cause underneath may be transient. |

Storage being temporarily unavailable is separated from the file being gone, and
catalog identity is separated from malformed input: the first of each pair can change
without a new upload, the second cannot. A job's own `max_attempts` can lower a
policy's ceiling but never raise it.

Two tests enumerate the codes from the ingestion modules themselves: one fails when a
code has no policy, the other when the registry declares a code nothing raises. Every
code also has a sentence in `app/services/ingestion_failure_messages.py`, which is
the only source of what a client is told about a failure.

### The default for an unclassified exception

An exception nothing classified takes `ingestion_worker_failed` and the default
policy: automatically retried on the standard backoff, up to the five-attempt
ceiling, then `dead_letter` with `failure_kind = 'exhausted'`, and retryable by an
operator after that. An unclassified exception is a bug rather than an input defect,
and a bug is as likely to be a restart, a connection fault, or a deploy-time fault as
a deterministic one. Retrying recovers those; refusing to retry would leave every job
hit by such a fault permanently failed. The ceiling bounds a genuinely deterministic
bug at five attempts.

A row written before this rule generally carries `ingestion_worker_failed`, so a job
that dead-lettered as `permanent` under the old exception-class rule becomes
operator-retryable. One wasted attempt is the cost, and the operator learns the real
cause from the retry.

### The upload status rule

Whenever the worker records a failure against an attempt — transient, permanent or
exhausted — an upload still in `processing` carries the failure code and the sentence
that code maps to on its `upload_metadata`, written in the same transaction.

Its status follows the job. While the job returns to `pending` for an automatic
retry the upload stays `processing`, because the queue still holds work for it and
`failed` there tells the uploader an ingestion is over that is not. `failed` is
written only when the job dead-letters: a permanent code, a needs-operator code, an
exhausted ceiling, or the reaper's exhausted lease. The lease reaper writes nothing
at all on a lease it returns to the queue: that lease has recorded no failure of the
work, and a cause there would hide the one the next attempt records behind
`attempt_lease_expired`. Its dead letter writes the same envelope an attempt would,
so `GET /ingestions/{job_id}` and the upload name one cause.

An upload that already reads `completed` is not touched: a failed reprocess keeps the
prior canonical generation, which the empty-replacement amendment of 2026-09-04
requires. A later attempt that curates rows drops the recorded cause and takes the
upload to `completed`, from `failed` or from `processing`.

The cause written there is built from the code, never from the exception.
`GET /data/{file_id}` returns `upload_metadata` whole, and exception text carries
server filesystem paths, SQL statements and bound parameters.

### The retry conflict

`POST /ingestions/{job_id}/retry` refuses a job whose source already has an active
generation with `409 ingestion_already_active`, naming that generation's `job_id`,
and translates a losing `uq_ingestion_jobs_active_source` violation into the same
409. A sibling can take the source's active generation between that read and the
commit, so the unique index is what enforces the rule and the precondition only
saves a doomed write. Any other integrity error is logged and re-raised.
`POST /ingestions/{data_source_id}/reprocess` names the active `job_id` on its race
path too.

`job_id` is null in one case: the winning generation reached a terminal state between
the violation and the read that names it. The source has no active generation at that
point, so the caller may retry immediately.

### Fault-injection coverage

The suite still has four crash barriers. The "during rollback" barrier now proves
the envelope rather than recording its absence: after the kill and the reaper's
requeue, the retry dead-letters permanently carrying `source_file_missing`, the
failing step `intake`, the pipeline's message, and no server path, and the upload
reads `failed` with that code on its metadata.

## Stable assay generations amendment (2026-09-05)

This supersedes the temporary assay-reprocess refusal above. Direct and forced
reprocess dispatch using the immutable persisted source kind and parse the retained
assay bytes with the stored interpretation. The database rejects any change to
`data_sources.source_kind`.

A sample is a stable physical identity unique within its run by `sample_code`.
`sample_imports` associates that identity with each source generation; the old
sample source/job fields retain historical first-import provenance only. Migration
preserves all existing sample and result identifiers and backfills associations.
Ingestion serializes sample resolution on the run, fills compatible absent metadata
with an audit event, and rejects conflicting name, time, timestamp, or phase with
`assay_sample_metadata_conflict`, identifying the row and existing source IDs.
Manual sample metadata is identified as manual when no import source exists.
Equal absolute sample instants remain the same physical sample after a supported
run rebase. Reprocessing preserves its stored rebased elapsed hours instead of
comparing or restoring the retained file's old relative coordinates. Different
absolute instants and conflicts in the remaining physical metadata still fail.

An assay generation writes one audit row: action `ingest` on target
`ingestion_job`, keyed `<job-id>:<attempt>:assay_generation`, whose `after` holds
the `data_source_id`, the `run_id`, `samples_created` and `assay_results_created`.
The row is required: a failed insert fails the generation and commits nothing. The
samples and results it creates have no row of their own. Filling an existing
sample's metadata writes one `update` row on that sample. A sample or assay result
created through the API writes one `create` row on it.

Generation reset and canonical replacement delete generation-owned assay results
and import associations, never physical samples. Replacement also removes legacy
source-owned assay results with no generation ID; source-less manual results are
retained. A failed attempt leaves the prior
generation, sample metadata, manual results and other sources unchanged. Successful
replacement uses current catalog unit conversion, supersedes prior source jobs and
publishes exactly one run revision in the worker's scientific transaction.

An assay generation supports exactly one result per sample/analyte. Exact duplicates
and rows differing in method, preparation or dilution are rejected before writes
with `assay_duplicate_result` and both physical CSV row numbers. These fields do not
create replicate identities. The database unique key remains the final safeguard.

## Assay crash-proof coverage amendment (2026-09-05)

The production worker fault suite now drives assay CSVs through initial ingestion
and reprocess and interrupts them after sample association staging, assay staging,
completion/audit staging, terminal result/revision staging, fenced terminal state, and (for reprocess)
canonical replacement. Every barrier is exercised with SIGKILL and with
`pg_terminate_backend` on the scientific connection. Separate readers verify that
only the prior canonical generation is visible; retry verifies stable sample IDs,
exact result/association counts, unique audit event keys and one revision increment.
The previous statement excluding all assay and connection-termination coverage is
superseded by this matrix. Separate assay initial/reprocess tests SIGKILL the worker after its scientific
commit and before acknowledgement, proving that completed work is neither reaped
nor published again.

## Historical synthetic assay preservation (2026-09-05)

Canonical assay-result replacement is limited to assay sources. Historical corpus
imports attached synthetic assay results without generation IDs to time-series
sources. Reprocessing a time-series source preserves those samples and results,
since the time-series pipeline cannot regenerate them.

## Corpus loader

The corpus loader (`db/corpus/loader.py`) writes each entry through the product writers.
It inserts the run, its events and its phases itself. It then:

- writes the time-series generation through `IngestionPipeline.run`;
- writes the entry's assay columns as an assay upload of their own
  (`ingest_assay_upload`, `db/corpus/assays.py`): a second source on the run, with its file
  in retained storage, ingested through `IngestionPipeline.run_assay`;
- moves the run from `draft` to `completed` through `publish_run_status`
  (`services/run_status_moves.py`), with the same audit row as an upload.

An assay column that reports no unit stays a time-series channel only, because an assay
upload refuses a result without a unit.

## Scientific crash matrix completion (2026-09-05)

The real-worker matrix now covers both initial ingestion and reprocess under
SIGKILL and `pg_terminate_backend` at these transaction boundaries:

| Source kind | Barriers after production writes |
| --- | --- |
| Time series | Intake, raw parse, normalized rows and mappings, validation, curated rows, completion audit, terminal result and run revision, fenced terminal state |
| Assay | Sample/import association, assay results, completion audit, terminal result and run revision, fenced terminal state |
| Both, reprocess only | Canonical generation replacement |

Mappings and normalized rows share one step and transaction; the normalization
barrier verifies both rather than introducing a second production persistence
boundary. Separate readers prove that raw/normalized/curated staging and mapping
changes are invisible before commit and absent after interruption. Recovery checks
exact counts and values, preservation of the prior generation until replacement,
one revision increment and unique audit event keys.

Both source kinds also lose the worker process after scientific commit but before
acknowledgement. The completed job cannot be reaped or claimed, and scientific IDs,
counts and the revision remain unchanged. Together these replace the earlier
four-barrier coverage statement and complete the missing crash contracts in #651.

## Empty initial ingestion amendment (2026-09-05)

Initial time-series ingestion now fails with `no_rows_parsed` when the parser
produces zero measurements, including header-only files, non-numeric values and
unparseable times. Its detail carries total rows, parsed rows and parser skip
counters. `no_columns_matched_metric_catalog` remains the code when parsed rows
exist but none normalize. Both leave the upload failed and an otherwise empty
completed run in draft; the worker terminally closes these permanent failures.
This supersedes the initial-ingestion exception in the empty replacement amendment.


## Synchronous remap retry amendment (2026-09-05)

`remap_metric_reprocess_failed` now allows neither automatic nor operator retry.
This supersedes that code's transient retry policy above: a caller already received
a synchronous failure, so later applying that job would contradict its response.
See the synchronous remap and request replay amendment in `measurement-rw.md`.


## Durable list polling and job statistics amendment (2026-09-05)

This supersedes the Recent uploads rediscovery limitation above. Both Recent
uploads and Data Library poll their bounded list while any returned job is
nonterminal. A refresh rediscovers durable progress with one list request,
including per-job statistics, without a detail request for each row.

Successful polling retains the one, two, four, five-second cadence and five-second
cap. Failed status reads use exponential backoff with jitter, capped at thirty
seconds to reduce load during outages and rate limiting; jitter remains present
at the cap. This failure-only cap supersedes the earlier five-second bound.
The status poller owns retries: transport and query-layer retries are disabled.
401, 403 and 404 pause automatic checks until manual retry. 429 identifies rate
limiting explicitly and uses the failure backoff. Focus, visibility and reconnect
refresh active checks; workspace changes and unmount cancel outstanding reads.

An unavailable status is a polite warning with manual retry, preserving the last
known progress rather than presenting an ingestion failure. A successful read
clears the warning. The upload page suppresses a duplicate list warning while
its current upload already displays that warning.

List output counts come from that job's persisted curate, assay_ingest and result
statistics, never the file's current canonical measurements. Missing statistics
are unknown, not zero. Superseded jobs retain their own counts; assay jobs show
samples and assay results. A retry resumes the same job and clears its previous
attempt statistics under the existing operator-retry rule.


## Rejected parse values

The parse step skips no cell. The plain CSV parser reads every cell of a file or
refuses the file under "Plain CSV reading" in `source-interpretation.md`, so the parse
step detail carries no skipped counters. A refusal fails the job before any row is
staged, as a permanent input failure under the rule's code. `error_detail` names where:
the `row` as a spreadsheet numbers it (the header is row 1; pandas does not count blank
lines), the zero-based `row_index` among data rows, the `column`, the `field` (`value`,
`time_hours` or `timestamp`) and the cell `value` as written, plus what the rule
compared it with. A timestamp refusal names the `row`, `column`, the trimmed `value` and
the `rule` from "Timestamp interpretation" in `source-interpretation.md`. The public
message names the row, column and value, with the value cut at sixty characters.


## Retry and reprocess on the command runner amendment (2026-10-28)

`POST /ingestions/{job_id}/retry` and `POST /ingestions/{data_source_id}/reprocess` run on
`run_scoped_command` as `ingestion.retry` and `ingestion.reprocess`, with technician as
the minimum role and no capability gate (`UNGATED_OPERATIONS`). Reprocess queues a new
job and requires `Idempotency-Key`; a request without one is
`422 idempotency_key_required`. Retry resets the job it names and creates nothing, so the
runner mints the key of a retry sent without one. A key outside the accepted pattern is
`422 idempotency_key_invalid` on both. Each refusal comes before anything is written.
Membership revoked during the request answers `404 {"code": "not_found"}` and commits
nothing.

Each command commits the job write, one `command_receipts` row (`status_code` 202,
`result_kind` `ingestion_job`, `result_id` the job) and one strict audit row on the job in
a single transaction: retry records an `update` with the job's `status`, `current_step`
and `job_attempt` before and after, and reprocess records a `create`. A failure anywhere
before the commit, the audit row included, leaves no job write, receipt or audit row. The
wake-up `NOTIFY` fires only at that commit.

A repeat of a request with the same key answers `202` with `Command-Replayed: true` and the
same `Command-Receipt-ID`, queues nothing and sends no `NOTIFY`, whether it arrives after
the original committed or while it was still running. The body is the job as it now
stands, read again through the workspace scope. The same key with a different job or
source is `409 idempotency_key_mismatch`. This amends the reprocess rule above: a direct
reprocess while the source has an active generation still answers
`409 ingestion_already_active`, unless it repeats the key of the request that queued that
generation, which replays it.

Retry locks the job row, not its source, inside the command and re-reads it before the
retry rules apply. A second technician retrying a job the worker has already claimed
therefore answers `409 ingestion_not_retryable` and leaves the worker's status, attempt and
lease untouched.

This amends "The retry conflict": the losing `uq_ingestion_jobs_active_source` violation is
translated after the runner's rollback, so the read that names the winner runs in a fresh
transaction; the answer is unchanged. A write that waits on another transaction's
uncommitted generation for the same source, or on a lock held on the job or source row,
waits at most `COMMAND_LOCK_TIMEOUT_MS` (5 s by default) and answers
`409 {"code": "command_busy"}` with `Retry-After: 1`, committing nothing.

`500 reprocessing_queue_creation_failed` is withdrawn. An unexpected failure while queueing
rolls the command back and answers the generic `500`, which carries no exception text. A
failure reading the job back after the commit answers the same `500` while the job and its
receipt stay committed; repeating the request with its key replays them.

## Single-attempt remap jobs amendment (2026-10-28)

Decided 2026-10-27 for issue #1340. `remap_metric` and `reverse_remap` jobs are queued
with `max_attempts = 1`. Their first failure dead-letters them with
`remap_metric_reprocess_failed`, and operator retry and `retry_allowed` refuse them by
job kind, so a remap job dead-lettered for `attempt_lease_expired` is not retryable
either. A failure inside the remap handler's savepoint commits the failed curation
action with the dead-lettered job and records its id as `curation_action_id`; a
database error outside it rolls the attempt back and records the terminal failure with
the audit event `<job>:<attempt>:failed`. The action records the requester in
`job.actor`, not the worker. This supersedes the "Synchronous remap retry amendment
(2026-09-05)": the caller now received a queued receipt, and the job's status reports
the failure. See the queued remap and reversal amendment in `measurement-rw.md`.

## Declared job and upload moves amendment (2026-11-07)

Decided for issue #1753 under ADR-0010. `INGESTION_JOB` and `UPLOADED_FILE` in
`core/ingestion_status.py` declare every status move an ingestion job and an uploaded
file make. A guard trigger on each table refuses any other pair when the status changes,
and an ORM write of one fails before flush. Existing rows are not judged, and
`trg_ingestion_jobs_lease_requires_running` still judges the lease at commit.

An ingestion job moves only along these pairs:

| From | To | Writer |
| --- | --- | --- |
| `pending`, `failed` | `running` | worker claim |
| `running` | `completed`, `failed` | pipeline |
| `running` | `superseded` | pipeline, deduplicating an automatic job |
| `running`, `failed` | `pending` | worker, for an automatic retry |
| `running`, `failed` | `dead_letter` | worker |
| `failed`, `dead_letter` | `pending` | operator retry |
| `completed`, `failed`, `dead_letter` | `superseded` | canonical replacement |

`superseded` has no exit. An uploaded file moves from `processing` to `completed` or
`failed`, from `failed` to `completed` when a later attempt curates rows, and from
`failed` back to `processing` on an operator retry. A `completed` upload never becomes
`failed` or `processing`.

This amends "Replay and visibility": canonical replacement supersedes only the source's
jobs in `completed`, `failed` or `dead_letter`, and clears their `error_message`,
`error_detail`, `failure_kind` and `terminal_failure` together. A job already
`superseded` is left as it is.

This amends "Retry and terminal states". An operator retry marks the job's worker payload
as an operator retry, and the job runs. The deduplication that supersedes a job when its
source already has a `completed` job applies only to automatic jobs. When an operator
retries an ingest or assay job whose source has a `completed` job, the attempt runs as a
reprocess: it replaces that canonical generation instead of publishing a second one
beside it. The retry also returns a `failed` upload to `processing` and drops its
recorded cause in the same transaction, because the upload's status follows the job. An
upload in `completed` stays there.

This amends "The upload status rule": the empty-ingestion demotion writes `failed` only
on an upload still in `processing`.

The attempt ceiling is decided in one place: a job is exhausted once its attempts reach
the lower of its own `max_attempts` and the ceiling of the policy that applies. The claim
uses the ingestion family's ceiling, a recorded failure its code's policy, and the lease
reaper the policy of `attempt_lease_expired`. Before this, the claim and the reaper used
the job's `max_attempts` alone.

`make stuck-states` lists an ingestion job past its deadline when it is `running` with a
lease that expired more than one lease length ago, or `pending` and claimable more than
one lease length after its `available_at`. It lists a job whose owner is absent when it
is `running` with no lease, or `pending` and never claimable because it carries
`terminal_failure` or has used its attempts. It lists an upload whose owner is absent
when it is `processing` and no `pending` or `running` job exists for its source. A
`failed` upload and a `dead_letter` job wait for a person and have no deadline.

## The demotion flag follows the run's move amendment (2026-11-07)

Decided for issue #1833. This amends "Empty initial ingestion amendment". An empty
ingestion that moves a run from `completed` to `draft` sets
`run_metadata.ingestion_incomplete` in the same transaction. A later attempt that curates
rows for the same source clears the flag only when its move from `draft` to `completed`
applies. When that attempt finds the run already `completed`, it clears the flag with an
audit row of its own that records the unchanged status and `ingestion_incomplete` going
from true to false. In any other status, such as `archived`, the flag stays and the
worker logs a warning; a later attempt restores the run once it is back in `draft` or
`completed`. The audit row of each move records `ingestion_incomplete` before and after
beside the status. A `PATCH` of the run's status leaves the flag as it is.

## Worker publication through the declared move amendment (2026-11-07)

Decided for issue #1843. The worker's fenced write of an attempt's outcome is a
compare-and-set through `transition`: it moves the job out of `running` only along a
pair `INGESTION_JOB` gives the writer that decided the outcome, the pipeline for
`completed` and `superseded` and the worker for a recorded failure's `pending` or
`dead_letter`. Any other outcome raises `MoveRefused` before the `UPDATE` is sent, and
the job keeps its lease until the reaper returns it. The guard trigger stays as the
database's own check.

This amends "Declared job and upload moves": a policy's attempt ceiling can lower the
ingestion family's ceiling but never raise it, because the claim stops at the family's
ceiling. `IngestionJob.attempts_exhausted` is the one predicate: the claim, the reaper,
a recorded failure and `make stuck-states` all use it.

## Ingestion list origin and starter filters amendment (2026-11-07)

`GET /api/ingestions` takes two more query filters, and the upload page uses both to
recover uploads still in flight after a reload.

- `origin` is `upload` or `curation`; any other value is a `422`. A job is `curation` when
  its worker kind is `remap_metric` or `reverse_remap`, or when it records a curation
  action. Everything else is `upload`, including a `reprocess` job, which a forced
  re-upload, `POST /ingestions/{data_source_id}/reprocess` and a readiness batch queue,
  and a job the synchronous pipeline ran with no worker payload.
- `started_by_me=true` keeps the jobs that a committed command receipt of the caller's
  principal names, as an `ingestion_job` or `duplicate_ingestion_job` result in the same
  workspace. It matches on principal ID, never on the display name in `actor`. Uploads,
  retries, reprocesses and curation commands write those receipts; a job the synchronous
  pipeline ran has none and is never the caller's.
- On load the upload page reads
  `?origin=upload&started_by_me=true&status=pending&status=running&limit=200` once and
  follows each job with the same per-job poll as an upload made on that page. This
  replaces the earlier statement that per-job polling does not resume after a refresh.

## Lease deadlines on the database clock amendment (2026-11-07)

Decided for #1868 under ADR-0010. This amends "Lease and claim" and "Retry and
terminal states". The worker measures every lease and backoff deadline on the database
clock, `statement_timestamp()`, never its host's clock. A claim takes a job whose
`available_at` has passed on that clock, the reaper takes a running job whose
`lease_expires_at` has, and publication's fence requires `lease_expires_at` to be after it.
A claim, a heartbeat, a reap, a recorded failure and an operator retry write
`claimed_at`, `heartbeat_at`, `lease_expires_at`, `available_at`, `completed_at`,
`last_error_at` and `updated_at` from one read of it, so a worker host whose clock drifts
neither reaps a live lease early nor leaves a lapsed one unreclaimed.

## Pipeline start and completion times on the database clock amendment (2026-11-08)

Decided for #1894. This extends "Lease deadlines on the database clock amendment
(2026-11-07)" from the worker to the pipeline it runs. `IngestionPipeline` writes a job's
`started_at` and `completed_at` from the database clock, `clock_timestamp()` read
through the pipeline's own session, never its host's clock. That applies when it starts or
resumes an attempt, completes it, supersedes it as a duplicate, or records a failure that
left the transaction usable. The audit row for each of those moves carries the value the
job row stores. After a database error the pipeline writes no completion time, because its
transaction is already aborted; the worker records that failure after its rollback, from
the database clock, as the 2026-11-07 amendment says.

## Failed remap job times on the database clock (2026-11-08)

Decided for #1916. This extends "Pipeline start and completion times on the database
clock amendment (2026-11-08)" to the remap handler. A failed metric remap or remap
reversal writes its job's `started_at` and `completed_at`, and the job snapshot its failed
curation action records, from the database clock through the remap handler's session.

## Upload status reads give up after ten failures (2026-11-08)

Decided for #1923. This extends "Durable list polling and job statistics amendment
(2026-09-05)" to the upload page's per-job poll and the Recent uploads and Data Library
list poll. After ten failed status reads in a row each stops automatic checks, including
on focus, visibility and reconnect, as 401, 403 and 404 do, and keeps the warning and the
last known progress. A manual retry resets the count and reads at once; it is disabled
while a read runs.

## Missing and non-finite source cells (2026-11-08)

Decided for #1344. This amends "Rejected parse values". The
time-series CSV parser, which the plain upload and the corpus loader share, and the assay
CSV parser read a numeric cell through one rule (`app/core/numeric_cells.py`), after
removing surrounding whitespace:

- A plain ASCII decimal with optional sign and exponent that is finite is a number.
  `1e3` is 1000; `1_000` and `1,5` are not numbers.
- A blank cell and the markers `NaN`, `NA`, `N/A`, `null`, `None` and the other pandas
  default missing-value strings, in any case, are missing.
- `inf`, `Infinity` and their signed forms, in any case, and a decimal that overflows
  are non-finite.
- Anything else is not a number.

pandas no longer removes a missing cell before the parser sees it. A time-series value
cell that is missing carries no reading. A value cell that is not a number fails the job
with `value_not_numeric`, and a non-finite value or `Time (h)` cell with
`non_finite_value`. A row whose time and value cells are both missing carries no source
reading, nor does a column with no non-blank cell.

An assay CSV still refuses the file on a `value`, `sample_time_hours` or `dilution_factor`
cell that is not a number, and a blank optional cell is still absent; the refusal's
context names the `row`, `field`, `value` and `reason` (`missing`, `non_finite` or
`not_numeric`). The ambr250 adapter keeps the value grammar of
`source-interpretation.md` and shares only its decimal grammar.

A finite value that is too large for a binary64 float once converted into its metric's
or analyte's canonical unit, such as `1e308 g/L` for a metric whose canonical unit is
`mg/L`, fails the job with `non_finite_value` on its first attempt and stores nothing.
This holds for a time-series channel from every producer and for an assay result from
every assay reader. The context names an assay cell by `row`, `column` and the value
read. It names a time-series reading by its `channel` (a wide table's header, a long
table's tag), the text of its `time` cell and its `value`, and keeps the stored
`row_index`, which counts rows differently for each reader and so is not shown as a row.
Both carry `field`, `unit` and `canonical_unit`.
`POST /api/samples/{sample_id}/assay-results` refuses the same value with `422` and a
detail of `code` `non_finite_value`, `message`, `unit` and `canonical_unit`.

## File data read removed (2026-11-08)

Decided for #1345 and #1347. `GET /data/{file_id}` is deleted. It returned bad-quality
rows by default and merged separate acquisitions of one metric into one variable, and no
frontend, MCP or delegated caller read it; `GET /runs/{run_id}/data` is the run-data read.
The rule of "The upload status rule" that a recorded cause is built from the code and
never from the exception stands: a duplicate upload of a failed file returns that cause as
a warning, and `GET /ingestions/{job_id}` returns the job's.
