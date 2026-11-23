# Scientific response jobs

A response job calculates one response result: one response for one run. Example: the
maximum titer of run R-12. This contract covers the trusted pilot plan, response
authoring, recompute, refresh and the jobs. It also covers the reads: the results table,
summary, completion, export, history and the preview of an unsaved response.

The `responses` capability is off unless `FEATURE_RESPONSES_ENABLED=true`. While it is
off, fermPlot refuses response authoring, recompute, refresh and preview with
`404 capability_unavailable`, and the worker claims no response job. The viewer reads
and the cancellation of a job stay available.

## Trusted pilot plan

The pilot plan lists the metrics and output units that a reviewer approved for response
calculations. fermPlot calculates a response only under an active plan that approves it.

An operator registers a plan with
`make pilot-catalogue CATALOGUE_ARGS='--plan p.json --register --actor NAME'`. The
command validates the reviewed `PilotCataloguePlan` against one bounded catalog snapshot.
It checks the catalog epoch last, stages a strict global audit entry and stores an
immutable registration. The registration holds the plan digest, the inspected catalog
digest and the epoch. An identical plan reuses its registration. `--activate` also points
the single control row at the registration and advances its control revision by exactly
one. The reviewer field records what the operator asserts. No HTTP route accepts a plan,
and no seed installs one.

`PilotCataloguePlan` has schema version 2. Each approval names the metric's
`canonical_unit_id` and an `absent_unit` rule, `withhold` or `adopt_canonical`, and its
rationale says why the rule holds. The plan schema refuses an approval that carries
`dimensionless` with `dimensionless_approval_removed`, naming the approval and the value.
The operator command reports that as an issue and writes nothing. No approval covers a
dimensionless output or rate basis. A response with one refuses with
`output_conversion_not_approved` or `rate_input_basis_not_approved`.

The pilot plan is the only place that accepts a missing unit. An approval with
`absent_unit: adopt_canonical` admits observations whose source gave no unit, behind the
mapping gate. No other review admits such an observation to a response job. An
observation without a unit returns after a reprocess of its source under an adopting
approval, or with a unit on the column mapping.

fermPlot reads a registration of schema version 1 as inactive. It stays immutable and in
the audit trail. Admission refuses with `pilot_plan_inactive`, a preview reports no
active plan, and rate activation refuses until an operator activates a schema-2 plan.

Admission needs an active registration whose epoch is the current catalog epoch. Its
approvals must cover the metric and the exact output identity of each selected version.
Admission reads the registration again under a share lock and checks the epoch just
before it commits. Each job pins the registration id and the plan digest. A job refuses
to publish under a different active registration. A catalog change makes every
registration stale until an operator registers and activates a new review.

A retained manifest records the consumed approval in plan identity schema version 2.
Manifests from version 1, with `dimensionless`, stay readable in history and diffs. A
changed `absent_unit` changes the plan digest, so retained results report `plan_changed`
until a scientist recomputes them.

## Response definitions

`GET` and `PUT /api/experiments/{experiment_id}/responses` follow the design-batch
protocol. The `PUT` needs a scientist, an editable study, an `Idempotency-Key` and the
study's exact `If-Match`. It validates the whole batch and refuses with pointers to the
items at fault. A malformed body gives `422 response_validation_failed`, and a broken
batch rule gives `design_validation_failed`. A study has at most 12 active responses.

A response keeps a stable identity. Its numerical content is an immutable
`experiment_response_spec_versions` row. The row holds the effective `ScientificSpecV1`,
its digest, the method, the metric and the output identity. A changed specification
creates the next version.

A batch advances the study's revisions once:

- A label or position edit advances only `record_revision`.
- A change of objective, target, range, primary flag or specification, a new response or
  a retirement also advances `context_revision`.

Among the active responses, exactly one is primary. The batch check and a deferred
database trigger (`fermplot_check_primary_response`) both keep this. A scientist retires
a response. An edit of a retired response gives `409 design_validation_failed` with the
item code `response_retired`. A second retirement of the same response changes nothing. No route
deletes a response; only the deletion of its study removes it. A response edit never
changes `Run.data_revision`.

A response's `analysis_scale` is `raw` unless the scientist declares `log` when creating
it. It lies outside the specification. An upsert that changes it on an existing response
refuses with `response_scale_immutable` ([study effects](study-effects.md#the-study-read)).

## Recompute admission

A scientist asks fermPlot to calculate selected responses for selected runs again.
`POST /api/experiments/{experiment_id}/responses/recompute` takes unique, ordered
`run_ids` (1 to 512) and active `spec_version_ids` (1 to 12), so at most 6,144 pairs. A
body outside those bounds gives `422 response_validation_failed`.

Unknown or foreign runs and versions give a generic 404 before the permission check and
before replay. Admission stops at the first other selection fault. It gives
`409 selection_ineligible` with the pointer and the code of that item:

- `run_archived`: the run is `archived`;
- `run_not_in_study`: the run is neither a member nor a current reference run of the study;
- `response_retired` or `response_version_stale`: the version is not the newest version
  of an active response;
- a plan refusal code: the active plan does not approve the output identity.

The study must be editable (`409 experiment_not_editable`). Without an active current plan
the command refuses with `pilot_plan_inactive` or `pilot_plan_stale`. A plan switch
during admission refuses with `pilot_plan_changed`.

The transaction takes its locks in this order: command key, live authority, workspace
control row, study, selected runs (key share) and response definitions (share). Then it
writes the batch and jobs, locks the active plan (share), checks the catalog epoch and
stages a strict audit entry.

Under the workspace control lock, admission skips a pair whose matching dependency job is
`queued` or `running`, whatever the command key. It queues a pair whose matching job is
terminal or that has none, so recompute still replaces `succeeded`, `failed` and
`cancelled` work. Only queued pairs count against the queue. A workspace holds at most
500 queued response jobs. A request that does not fit refuses whole with
`queue_capacity_exceeded` and the queued, available and requested counts.

Success is a reference-only `202` receipt that names the immutable batch. The batch
records how many jobs it queued, `0` when every selected pair has a live job. The receipt
does not list skipped pairs. Replay returns the receipt before checking a now-stale
`If-Match`.

Each response job stores the request hash, the method implementation digest, the plan
registration and the dependency pins. Its job row stores the initiating credential that
the shared authority helper read. The database keeps all of these immutable.

## Automatic refresh

When a scientist opens an editable analysis, the screen may ask for a bounded refresh
through `POST /api/experiments/{experiment_id}/responses/refresh`. Reads stay read-only;
the refresh is a separate scientist command. It keeps the command, visibility,
capability, idempotency and study precondition rules of recompute.

fermPlot derives each pair's dependencies from the effective specification, the run's
data revision, the catalog epoch, the plan, the evaluator and the resolver. Under the
workspace admission lock it gives one job to matching work across clients and command
keys. Refresh queues a pair only when its cell is not current and no matching job is
live. It also skips a pair whose matching job ended `failed` or `cancelled`, unless the
request sets `retry_failed`. Only queued pairs count against the queue.

A new job runs under the authority of the scientist who asked for it. It never extends
or takes over the credential of an existing job.

## Jobs and cancellation

A response job is one row of `jobs` with kind `response` ([jobs](jobs.md)) and one
`response_jobs` row, its subject, with the same id. The job row holds the state, attempt
count, lease, deadlines, registered backend, cancel request, error code, control revision
and queue position. The subject holds what the job calculates and what it produced. That
is the run, the response, the version, the request hash, the method and implementation
digests, the dependency pins, the plan and the result references.

The subject is immutable, except that the job sets its result references once. Deferred
triggers on both tables keep a job `succeeded` exactly when its subject names a result
(`trg_response_jobs_outcome`, `trg_jobs_response_outcome`). The state moves are the jobs
contract's.

`GET /api/experiments/{experiment_id}/response-jobs` and `GET /api/response-jobs/{job_id}`
return the state (`queued`, `running`, `succeeded`, `failed` or `cancelled`), the closed
failure code, the attempt count, the control revision, the cancellation and the result
references. Host, process, backend, token and credential identity never leave the
database. The job ETag is `"response_job:<id>:<control_revision>"`. The control revision
advances by exactly one for each state change and each cancel request; a heartbeat does
not change it.

`POST /api/response-jobs/{job_id}/cancel` needs that ETag (`428` without it, `412` when it
differs) and the shared key. A queued job becomes `cancelled` at once. A running job
records the request, so its next heartbeat and its publishing transaction refuse. A
terminal job, or one with a cancel request, gives a successful reference-only no-op
without an audit entry.

Cancellation is the one response command that runs while the `responses` capability is
off. `response_job.cancel` is in `UNGATED_OPERATIONS` (`app/services/command_receipts.py`).
It keeps scientist authority, visibility, receipt replay, the precondition, the deadline
and the final credential check. No capability gates curation either, so the curation
commands are in the same set, and they keep the same checks. A command outside
`UNGATED_OPERATIONS` must name a capability. While the capability is off, the worker claims no response
job, and queued jobs wait.

A worker claims a job at most three times. A claim fixes an SQL deadline of 300 s and a
wall deadline of 600 s. It also takes a renewable lease of 120 s, with a heartbeat each
20 s. Only `lease_expired`, `worker_stopped`, `busy_contention` and `catalogue_changed`
retry. A workspace runs at most two response jobs at once. A job holds one of these slots
while it is `running` or while the job row names its backend.

## Execution

The worker's response loop thread (`KindLoop`, `workers/job_loop.py`) claims a job under
the workspace control row. It calls the kind's body (`workers/response_control.py`) in the
worker process, with a watch thread (`workers/job_watch.py`) beside it. Each kind has one
loop thread, which runs one job at a time.

The claim writes `claimed_at` from the database clock and measures the lease and the
deadlines from it. Right after the claim, the loop reads the database clock once. It turns
the claim's `wall_deadline_at` into a `monotonic()` instant (`wall_deadline_monotonic`).
The body's guard refuses from that instant, and the watch's 5 s backstop counts from it.
No host wall clock enters either.

The watch heartbeats on its own connection. When the lease, a cancellation or a stopping
worker refuses work, the watch sets the body's stop event. It cancels the running
statement of the registered backend. While the body runs on, it terminates that backend
each 5 s until it confirms the backend is gone. The body's guard refuses at its next
checkpoint.

A body still running 5 s after its wall deadline ends the worker process with exit code
70. That timer is separate from the heartbeat, so a heartbeat blocked on its connection
does not delay it. When the body returns, the thread terminates the registered backend by
PID, start time and application name. It then releases the claim, with the backend's
absence confirmed or not.

Release follows the jobs contract. A retryable code with an unconfirmed backend keeps the
job `running` with its slot until the reaper confirms the backend gone. The reaper records
a lapsed lease as `lease_expired`. Release, the reaper and the publishing transaction all
lock the job row, and whichever commits first wins.

While the job row names a backend, the claim's SQL deadline applies at checkpoints and
through cancellation and termination of that backend. Either way, the attempt fails with
`sql_deadline_exceeded`. A lock timeout while publishing, after the science connection
closed, is `busy_contention` and retries. The wall deadline alone bounds pure calculation
after the science connection closes.

The heartbeat locks the job row under the 2,000 ms control lock timeout. The publishing
transaction holds that row from its check to its commit, for up to its 60 s budget
(`PUBLICATION_BUDGET_MS`). A heartbeat that cannot take the row is a missed beat: the
watch logs it and beats again one interval later. The worker refuses to start unless the
lease is longer than the 60 s budget plus one heartbeat interval
(`require_lease_outlasts_publication`).

Response jobs, saved-output jobs and previews run in the worker process. The worker
container's memory limit bounds them together with ingestion. A job that exhausts it ends
the worker, and the reaper recovers its job like any job of a lost worker.

### A worker stop

SIGTERM or SIGINT sets the worker's stopping event. The watch sets its body's stop event,
and the body's guard refuses with `worker_stopped` at its next checkpoint. The thread
terminates the registered backend by identity and releases the claim as `worker_stopped`.

- With attempts left, the job returns to `queued`. An unconfirmed backend keeps it
  `running` for the reaper.
- A job with a cancel request becomes `cancelled`.
- A job that already published keeps `succeeded`.
- On the last attempt, the job ends `failed` with `worker_stopped`. It keeps the backend
  registered, and with it the slot, until the reaper confirms the backend gone.

The preview kind sets `finishes_on_stop`, so a running preview finishes within its ten
seconds. The worker's compose `stop_grace_period` is 75 s
(`docker-compose.base.yml`). It outlasts the 60 s lock bound and the release after it, so
a redeploy releases a running job as `worker_stopped`. Without it, the reaper would
record `lease_expired`.

## Publishing a result

A cell of the study's results table is one response for one run. A cell has a current
pointer (`experiment_response_results`) once a result publishes to it. The pointer
names the response result that the table shows.

The job body publishes in one transaction, in this order:

1. the retained-file exclusion;
2. live authority, capacity, budget and storage reservation (retained-execution service);
3. the study (share);
4. sources, uploads and the run (service);
5. the response (share), the job and its subject (update), the current pointer (update)
   and the active plan (share);
6. the catalog epoch check, the manifest graph, the execution, the result and the RUN
   audit entry (service);
7. the conditional pointer move, the subject's result, `finish` and the RESPONSE_JOB
   audit entry;
8. a recheck of the capability and the session, then the commit.

Before it calculates, the worker checks the evaluator and the resolver that the job
pins. A mismatch refuses the job with `implementation_changed`. Before it publishes, it
checks the prepared run revision, the catalog epoch and the resolver against the pins
of the admission.

`finish` names the claim's lease token. It refuses a lost, lapsed or cancelled claim. Thus
an owner that lost its claim, or whose body outlived its lease, publishes nothing. A
retired response refuses with `response_retired`, a newer version with
`spec_version_stale` and a different plan with `plan_changed`.

A job creates or moves the pointer only while the study is editable. It also needs the
newest version, the current plan, matching run and catalog generations and current
membership. Its `published_at` comes from the database clock,
read after the check. The database trigger refuses a move to an older version, data
revision, catalog epoch or `published_at`. Between jobs with the same dependency digest,
it refuses a move to an earlier admission.

An earlier admission with other dependencies may replace the pointer under two
conditions. Its job is `running` or `succeeded`, and the pointer names the active plan
(`fermplot_order_response_results`). Example: a scientist switches the plan away and back
while the job runs. A valid older result stays in history with a `succeeded` job. A failed
refresh leaves the earlier pointer. Completion pins, report edition pins and earlier executions never
change. Admission order is the job's `enqueue_order`, never a transaction start time.

Each audit entry that a job writes carries `request_id` `worker:<job id>`. It also carries
the job's `principal_id` and `receipt_id`: the principal and the command receipt that
queued it. This covers the RUN and RESPONSE_JOB entries of publishing and the entry of
each settled attempt.

## Closed failure codes

`ResponseFailureCode` (`core/response_job_status.py`) lists every code that a response job
fails with. The API returns `failure_code` as that closed set.
`docs/ops/response-runtime.md` gives the meaning of each code and whether it retries. The
job body raises only these codes. A refusal with an undeclared code, and any other
exception, becomes `internal_error`. The loop's own codes (`cancelled`, `lease_lost`,
`lease_expired`, `deadline_exceeded`, `worker_stopped`) are in the set. `jobs.error_code`
serves every kind and has no CHECK for one kind.

## The session of deferred work

Deferred work is a job that publishes after the request that queued it ends: a response
job or an artifact request. Work that a browser session starts stores the session
family's id in its credential snapshot.

Before it publishes, the job checks the session family under a share lock. The family is
live while all three hold:

- nobody revoked it;
- it is inside its refresh window;
- it started less than the session lifetime ago. `JWT_SESSION_TTL_SECONDS` sets the
  lifetime, 30 days by default, counted from `user_sessions.created_at`. A rotation does
  not extend it.

The one session-liveness predicate (`session_live`, `app/core/auth.py`) decides this. The
access token's own expiry does not decide it. Example: a job queued a minute before its
access token expires publishes once the browser refreshes. A sign-out, password change,
reuse detection or deactivation before that refuses the job: `authority_revoked` for
response jobs, `authorization_revoked` for artifact requests. fermPlot matches an API key
against its live hash, and checks a delegated credential against its own expiry.

Refresh, reads, command admission and deferred work all use the same predicate. A family
past its lifetime refuses however recently it rotated. Each path gives its refusal for a
family past the refresh window:

- refresh: `401 invalid_refresh_token`;
- a read: the `401` of an expired access token;
- a command: `401 credential_revoked`;
- deferred work: revoked authority.

fermPlot does not mark such a family revoked; the purge deletes it with every other
family that is not live. A session lifetime shorter than the
refresh lifetime ends each session at that age, because the shorter bound decides.

fermPlot writes and measures every session time on the database clock at the statement
that reads it, `statement_timestamp()`. It never uses the application host's clock or the
transaction's start time. `created_at`, `last_rotated_at` and `revoked_at` come from it.
The refresh window, the session lifetime, the rotation grace and the demo session cap
count against it. Thus a late check, such as deferred work's recheck or admission after
an advisory lock wait, refuses a family that lapsed after the transaction began.

A command that commits in its admitting transaction decides liveness once, at admission.
The session row stays share-locked until commit. A family that reaches the end of its
refresh window or lifetime after admission does not undo the command. The command's own
writes can still revoke its session: an administrator who sets their own password
revokes their own session in the same change.

Revoking every family of an account changes only the families that nobody revoked yet. A
family revoked earlier keeps its first `revoked_at` and `revoked_reason`. This includes a
revocation that commits while the bulk revocation waits for its row. Example: a sign-out
followed by a deactivation stays `logout`.

## Prepared matrix

The results table of a study shows one row for each run and one column for each
response. `GET /api/experiments/{experiment_id}/matrix` returns it to a viewer as one
detached, coherent page, with `private, no-store`.

- `run_ids` optionally selects ordered members.
- `reference_run_ids` opts into at most 12 labeled reference runs. It includes removed
  reference runs, and the row shows that state.
- `response_ids` selects at most 12 active responses in the given order. Without it, the
  table shows the first four in definition order.
- The page size defaults to 50, at most 200.
- `sort_response_id` must name a selected column (`matrix_sort_response_not_selected`).
  `direction=asc|desc` orders current finite values only, nulls last, then by UUID.
- Without a sort, explicit runs keep the given order, and UUID orders the other rows.

The shared `prepare_study` projection resolves the whole selected cohort before it pages
the table. `resolved_run_ids` names that ordered cohort. `totals` reports complete,
disjoint counts by role, block, archive state and membership. `unexecuted_units` counts
active planned units without a run, and no empty planned unit makes a run.

A cell is current when it consumed the active specification, version and method and
resolver implementations. It must also have consumed the run's data revision, the
catalog epoch and the active plan id and digest. `stale_reasons`
(`services/response_dependencies.py`) is the one comparison. A saved table or KPI
artifact judges its cells with it ([artifacts](artifacts.md)). A study context or name
edit never makes an unchanged number stale.

The immutable scalar outcome and the frozen labels of the consumed output and
acquisition stay separate from freshness and from the latest job state. A retained
payload that fermPlot cannot use shows as unavailable, never as a `missing` response
result. This read does not verify file integrity.

A complete selected cohort holds up to 500 home runs and 12 reference runs. A larger
cohort returns bounded UUID pages with `over_capacity=true` and `cohort_complete=false`.
Its `resolved_run_ids` names the returned page only. A complete operation, a value sort or
any table control below refuses such a cohort with `409 prepared_cohort_over_capacity`. The
projection and its selected database payloads have a 5 MiB budget; above it the read
refuses with `413 prepared_payload_too_large`. The scientific read statement, lock and
transaction deadlines also bound the counts and queries.

### Table controls

The table offers factor columns, one typed sort, treatment grouping and at most one
numeric value filter. These select what the table shows. They calculate nothing, read no
observation, write no response result and change no summary eligibility.

A factor column shows one immutable factor version, with its stable factor identity,
name, numeric or categorical type and unit. Different versions or units never share a
column. fermPlot derives the columns from the factor values of the whole selected cohort,
before filtering or paging. The factor source is `planned` or `recorded`
(`condition_kind`). Any factor control needs it, and the screen starts with planned. A
missing recorded factor value stays missing and never takes the planned value. Rows keep
all their factor values, also those of hidden columns and of the other source. Reference
and unplanned rows keep their own state and never take factor values from the home study.

One sort names the run name, sample role, block, one selected factor-version column or
one selected response column, ascending or descending. A column that the request does
not select refuses with `matrix_sort_factor_not_selected` or
`matrix_sort_response_not_selected`. Numeric factors compare as exact decimals. Categorical
factors, names, roles and blocks compare by case-sensitive Unicode code point. A response
sort uses current finite values only. Missing factors, absent roles or blocks and unusable
response values sort last in both directions. Ascending run UUID breaks every tie. A
request cannot carry both the typed sort and `sort_response_id`, which keeps its own
meaning. Without a sort or grouping, explicit runs keep the given order and UUID orders
the other rows. Grouping without a sort uses UUID order.

The value filter names a displayed numeric factor-version column or a selected response,
an operator (`lt`, `lte`, `eq`, `gte` or `gt`) and a finite decimal threshold. It uses the
selected factor source and the factor version's unit, or the response's output unit. It
converts no unit. A factor compares as an exact decimal. A response compares by the exact
decimal spelling of its serialized value. A row without the factor does not match, nor
does a reference run without factor values. A cell that is stale, unavailable, without a
result or not a value does not match either. A reference run with a current numeric
value can match; the summary's exclusion of reference runs does not apply to the table.
The screen labels the filter "Table only".

A treatment is a set of rows that share membership, sample role, design role and block
label. They also share the replicate group label, or its absence, and every factor value
of the selected source. A factor value comprises the factor id, the factor version id, the
numeric or categorical value, the unit id and the dimensionless flag. Hidden columns
count too. fermPlot orders the factor values of a treatment by factor id and factor
version id before it derives the identity. Equal decimals in different spellings are the
same value. Different blocks,
roles or non-null replicate groups never merge, and a missing replicate group differs from
any group. Replicate kind and placement stay visible and claim no statistical
independence. Each of these rows forms a group of its own, named by its run UUID:

- an unplanned row;
- a reference run without its own factor values;
- a row that lacks a value for a factor that the selected source uses anywhere in the
  cohort before the filter.

An empty set of factor values makes no treatment group.

The table filters first, then sorts. Grouping walks the sorted matching rows, orders the
groups by their first row, and keeps that order inside each group. fermPlot flattens
complete groups before it cuts the page. Thus a sorted grouped table shows treatment
groups ordered by their first matching run. Group identity comes from the treatment only,
never from row order, page position, threshold or sort. For each group, a page gives the
matching size, the visible size and the index of the first visible member. It also says
whether the group continues before or after the page. A continued group repeats its
header. Paging counts runs, never headers, and never repeats a run to fill a page.

The 500-run, 12-reference and 5 MiB limits apply to the selected cohort before any
filter, sort, grouping or paging. A narrow filter cannot admit a cohort above the limits.
`totals` and `unexecuted_units` ignore the filter. `filtered_runs` reports the matching
count, zero included. On a complete cohort `resolved_run_ids` holds the whole matching
order before paging. On an incomplete page it names that page only, and `filtered_runs`
is null. A change of selection resets the offset to zero.

On the GET routes, `factor_version_ids` is a bounded JSON UUID array. Without it the
table uses the default columns, and `[]` hides factor columns. `sort` and `value_filter`
each hold one bounded JSON object. The run, reference and response parameters keep their
encoding. A scientific table query (`TableQuery`) carries these controls as native arrays
and objects.

These all keep the same controls, resolved identities, counts and grouping: route
validation, frontend validation, the request state, `TableQuery` and both matrix exports.
An export describes its selected page, never every matching row. Summary requests omit
the table's factor columns, factor source, filter, grouping and sort. The summary keeps its own factor selection and eligibility.

Frozen completion and artifact payloads stay immutable. Parsing and serializing an older
retained object keeps the newer fields absent, including in embedded selection and query
objects. Its canonical serialization gives the same bytes as before. Older sort fields stay readable unchanged. A new
projection of frozen evidence may derive selection and group data from that evidence
only. It never reads current labels, factor values, pointers or catalog data, and never
changes the stored copy.

## Response-input metadata discovery

When a scientist writes a response, the screen lists the recorded acquisitions, events
and phases that the response can use. The viewer-scoped routes are
`GET /api/experiments/{experiment_id}/response-input-runs` and its `/{run_id}/acquisitions`,
`/{run_id}/events` and `/{run_id}/phases` children.

The run page defaults to current home members that are not `archived`.
`include_references=true` adds current labeled reference runs. `include_archived=true`
adds archived members with their status. A child page needs current home membership,
unless `as_reference=true` selects current reference membership. A run that moved away
stays readable that way while it is a current reference. A removed reference run, and a
run that moved away and is no current reference, give a generic 404. A reference run never takes the home
study's factor values.

Each page has `total` for the whole filtered scope, `limit` (default 50, at most 200),
`offset` and `selection_mode`. The optional unique `ids` (1 to 200) returns the whole
selected set in the given order and needs offset zero. A missing or foreign id gives a
generic 404, and `total` still describes the whole filtered scope.

- Runs sort by name, then UUID. Acquisitions and phases sort by UUID. Events sort by
  timestamp, nulls last, then UUID.
- Filters are a bounded literal search on run name or acquisition label, the source kind
  for acquisitions, and the exact event or phase type.
- Each page includes the study's record and context revisions. A child page also includes
  the run's data revision and its home or reference identity.

An acquisition row records an identity. It claims nothing about metric, quality, unit or
scientific eligibility. The page shows the known native-origin fields and the declared
instrument, channel and technical replicate labels as stored. An event can lack an
instant, and a phase bound can be open or tied to an event. The read uses no chart points,
observations, calculated durations, metadata blobs, event resolution, file walks or
evaluator.

The query checks the total selected metadata size against 256 KiB before it loads rows.
The serialized page obeys the same limit (`413 response_input_metadata_too_large`). The
scientific snapshot deadlines apply. Every answer, success or refusal, is `no-store`.

`GET /api/metric-types/selected` resolves 1 to 12 unique, ordered global metric UUIDs
for a signed-in caller. It returns each compact label, the active and review flags and
the catalog epoch, or `404 metric_not_found`. A browse filter on activity or review never
hides a saved selection, and `is_reviewed` grants no pilot-plan approval. The
`/metrics/{code}` route still accepts the literal metric code `selected`.

## Descriptive prepared summaries

`GET /api/experiments/{experiment_id}/summary` shows, for each response, the counts,
statistics and ranks of the runs that it can compare. It reads the same complete,
bounded prepared snapshot as the table. It never runs a method or reads observations. It
pages members after all exclusions, block statistics and ranks. It refuses an incomplete
cohort.

Each selected run counts once in the candidate count of a response. The first matching
exclusion applies (`summary_exclusion`, `services/study_summary.py`). The order is:
reference run, `archived`, unplanned, blank or unclassified role, not current, not a
value. The response and each declared block report these disjoint counts. An empty
eligible block stays visible. Planned units without a run stay a separate count. An
eligible run is a current value for a treatment or control run of the home study.
Replicate declarations show without a claim of independence.

Each declared block, and the unblocked runs apart, reports the run count, minimum,
median, maximum and arithmetic mean. It reports the same for its treatment and control
runs. fermPlot does not adjust values by the controls of another block. Maximize and
minimize rank current values. Target ranks the exact absolute distance from the decimal target.
Equal scores share a dense rank; UUID orders ties for display only. The ranking spans the
whole eligible cohort and keeps each run's block. Within-range reports inclusive counts
and no rank, and descriptive has no rank. The summary describes recorded runs. It claims
no causal effect and no statistical significance.

Each member carries `tied`. It is true when another eligible member of the ranked cohort
has the same dense rank, and false for an objective without rank. fermPlot computes it
before paging, so a tie across a page boundary shows on both pages. A viewer reads the
field and does not compare ranks within a page.

A factor summary needs a factor id and an explicit source, `planned` or `recorded`
(`condition_kind`). It groups exact values by the consumed factor version inside each
block. A missing recorded value counts as missing and never takes the planned value. The
answer keeps the scope, context, catalog, plan and execution identities and obeys the
5 MiB limit.

### Summary plot

A primary summary factor adds `plot.points` to each response. The list is complete and
unpaged, from the same loop and snapshot as the statistics and the member page. Each
eligible run appears once, ordered by UUID, with its unchanged value and its execution,
result and input-manifest pins. Member rank, offset and limit never restrict or reorder the points.
The answer's run context supplies names, blocks, roles and replicate labels. A plot never
joins separately paged table or member answers. Without a primary factor, `plot` is null.

`second_factor_id` selects a second, distinct factor. It needs `factor_id` and uses the
same `condition_kind`. fermPlot resolves both factors in the visible study; an unknown or
hidden factor gives a generic 404. Each point keeps each selected factor's version, label,
exact numeric string or categorical value, unit and dimensionless flag. A missing value
is null, also for recorded values, and never takes the planned value. A point without a
primary value stays eligible, and the plot shows it in a labeled missing-value strip,
never at zero.

The plot places numeric factors on a numeric axis and categorical factors in columns, and
keeps incompatible primary versions apart. Each declared block, and the unblocked runs,
form a facet. The second factor's color shows its levels in the same facet. One dot is one
eligible run. A fixed horizontal pixel offset may separate dots at the same place, and
never changes a value. The level means come from the block and factor statistics. Those
means include every level of the second factor, and the labels say so. The plot adds no
fit, adjustment, effect, significance or independence claim.

For a within-range objective, the low and high bounds show as horizontal limits, with
the inclusive counts. The complete-cohort and 5 MiB limits apply to the larger answer. A
request above them refuses whole; fermPlot never truncates or thins the points. The summary
keeps its statistics and its paged member table on screen beside the plot. The plot
adds no observation read, method, retained store, artifact kind or query kind. Summary
fields absent from older retained data stay absent on serialization.

## Prepared completion

When a scientist completes a study, the completion snapshot freezes the response results
through `prepare_study`. It covers every home run, every current reference run and every
active response, up to twelve (`prepared_responses_over_capacity` above that). Its
response manifest, schema version 2, keeps the complete detached table and the response
labels and objectives. It also keeps the active and consumed specifications, the exact
outcomes, the freshness reasons and the evidence identities. Archived and reference runs
stay labeled. Summary eligibility does not change what completion covers.

These states need an explicit acknowledgment and a written reason
(`409 completion_acknowledgment_required` with the reasons):

- a cell without a result, or with an unavailable, stale or non-value result;
- no response definitions;
- planned units without a run.

Current values need no acknowledgment. While the `responses` capability is off,
completion stores the version 1 unavailable manifest. It needs
`acknowledge_incomplete: true` and a reason that the scientist writes. Without either,
it gives `409 completion_acknowledgment_required` with `responses_unavailable` in
`reasons`.

Completion locks the study, the runs in UUID order, the active responses in UUID order
and the current pointers in run and response order. It then locks the active plan and
checks the catalog epoch last. The context and the frozen table must consume the same
epoch, and a changed plan refuses with `completion_plan_changed`. Completion runs no
method, reads no observations and writes no job or execution. The snapshot, its pins,
the change, the audit entry and the receipt commit or roll back together.

`experiment_completion_scalar_pins` keeps the immutable link between snapshot, run,
response, specification, execution, result and input manifest. Composite foreign keys and
a deferred check against the whole manifest keep it. The database admits pins only while
the server writes that snapshot. A pointer id never serves as a lasting identity. Version
1 snapshots stay readable as they are. A snapshot keeps the 8 MiB context and 16 MiB
response-manifest limits, and the frozen table obeys its 5 MiB limit. Snapshot lists load
metadata only. A snapshot's detail shows the typed manifest and a bounded page of pins.

## Prepared and frozen scalar exports

The study export takes `representation=matrix` beside its default design export. JSON
gives the same selected prepared table. CSV gives one shared row for the selection,
definitions and specifications. Then it gives fixed-order cells for each run and
response, with context, consumed evidence, outcome, freshness and the job state. The
complete cohort identities and disjoint totals come before the page. The CSV safety rules
and the 16 MiB limit apply.

Both exports need viewer access in the workspace, run under the scientific read
deadlines and answer `Cache-Control: private, no-store`.

A completion export reads only the frozen manifest, with its original labels, units,
objectives, memberships and evidence. It never reads current pointers or current catalog
labels. A version 1 unavailable snapshot keeps its design export and refuses the matrix
export with `409 completion_responses_unavailable`.

## Response history

`GET /api/experiments/{experiment_id}/responses/{response_id}/history` and `/diff` show a
viewer the earlier results of one cell and compare two of them. They read the immutable
links between job, execution, result and manifest, in the same workspace. A foreign or
mixed nested id gives a generic 404. The comparison shows scientific evidence, including
the window proof, apart from incidental execution and build identifiers. Older formats
stay readable. fermPlot never rebuilds an old admission's dependencies from today's state.
Retention, signed expiry and live revocation checks apply. History returns 20 entries
by default and at most 100 on a page. History and diff check the size of the selected
data before they load it, and they cap the serialized answer at 5 MiB. Above either
limit they give `413 response_history_too_large`.

The entry whose result the cell's pointer names carries `publication`. Its
`freshness_reasons` are those that `stale_reasons` gives the table's cell. Every other
entry has `publication` null. A published result is current only when it has no reason.

## Unsaved-definition preview

`POST /api/experiments/{experiment_id}/responses/preview` calculates an unsaved
`ScientificSpecV1` for one selected run and publishes nothing. A scientist sees the value
before saving the response. It takes no receipt, no `If-Match` and makes no version. The
work is a `preview` job on `jobs` whose `receipt_id` is null. `response_previews` holds
its request and its bounded payload under the job's id.

The caller needs scientist authority, the `responses` capability and visibility of every
nested object. The route resolves each run that the request or an acquisition, phase or
event binding names, in the study and workspace, before any role detail. Each bound object
must belong to its bound run. The plan is the server's active registration; the request
cannot choose one.

### Budget

The preview has these limits:

- ten seconds in total from admission, for dispatch, the capped count, source hashing,
  extraction, calculation and the release of the output;
- five seconds for each SQL statement of the scientific snapshot, and at most 250 ms of
  wait for a lock there;
- 1,000,000 eligible input rows, a 5 MiB payload and a 64 KiB request;
- one attempt, with no retry and no move onto the background job's 300 s and 600 s limits.

The admission transaction waits at most 2,000 ms for a lock, under a 5,000 ms transaction
total. It waits on the workspace control row, which a recompute holds inside its own
command. A wait that runs out answers `503 {"code": "preview_busy"}` with `Retry-After: 1`
and writes nothing. Release and cancellation wait at most 250 ms for a lock.

`admit_preparation` reads the database clock after the principal's advisory lock and the
workspace control row lock. The minute's rate, the live count, `admitted_at` and
`expires_at` all use that instant. The preview takes `deadline_at` on its subject row
from its admission, and nothing renews it. A heartbeat renews only the claim's 5 s lease.
An early release writes `finished_at` from the database clock too, since the table needs
`finished_at >= admitted_at`. A preview above any limit gets a structured refusal.

### Calculation

The preview and the retained calculation run one shared streaming core. The retained path
attaches its chunk writer and keeps every observation and provenance record. The preview
attaches none and keeps only the bounded source evidence of the same checks. Selection,
eligibility, acquisition choice, window resolution, unit identity, source integrity and
all five scalar methods are one code path. Thus a preview and a retained result from the
same specification and input snapshot agree.

The preview kind's loop thread runs one preview at a time. The body reads its subject row
again. It refuses at once with `preview_deadline_exceeded` when `deadline_at` has passed.
It restores the initiating authority from the job row and checks it live, then the
capability, the request digest and the plan registration. It calculates under the guard of
the response kind, which registers the backend on the job. Its deadline is the earlier of
the claim's wall deadline and `deadline_at`, as a `monotonic()` instant from the database
clock.

The body publishes in one transaction. It locks the job under the claim's lease token,
stores the payload on the subject row and ends the job `succeeded`. A claim that lost its
lease, ran out, passed its deadline or saw a cancellation stores nothing. The database
accepts a payload only while the job is `running`, and keeps every other column of the
subject row fixed.

### The route's wait and release

The route admits and commits. Inside the admission transaction, after its locks, it reads
the database clock once. It turns `deadline_at` into a `monotonic()` stop time. It polls
the job until the job is terminal or the stop time passes, and takes the payload once.
At the stop time the wait gives up with `preview_runtime_unavailable`. The release's
transaction budget is the time left until the stop time.

A job that the queue or the loop ended maps to a preview code:

- `cancelled` gives `preview_cancelled`;
- `deadline_exceeded` gives `preview_deadline_exceeded`;
- `lease_expired` and `lease_lost` give `preview_runtime_unavailable`;
- `internal_error` gives `preview_internal_error`.

A code that the body gave the job is the preview's code.

On a caller disconnect, a busy poll or the deadline, the route asks to cancel the job.
That outranks every other outcome and clears a payload that the job already stored,
because that caller never receives it. Release clears the payload whether or not it hands
it over. It withholds the payload while the job has a backend registered. It checks the
capability, the caller's live authority, the plan and the credential again. The caller
must be the principal that asked, in its workspace. Thus a revoked, expired, replanned or
unproven request never receives private scientific output.

### Slot occupancy

Admission takes a preparation slot and charges it to the job. The transaction that frees
the job's slot frees it too. That happens when the job ends with no backend registered,
or when the reaper proves that backend gone. The admission expires at the preview's
deadline. An unfinished admission still counts for 5 s more; after that only a job with a
registered backend holds it.

`cancel_preview` (`app/services/response_preview.py`) cancels a queued preview job at
once. It finishes its admission in the same transaction, so a caller who leaves gets the
slot back at once. A claimed preview keeps its admission until its loop sees the body
return and the backend gone. The cancel and the claim both lock the job row. A claim skips
a job whose cancel is in flight. A cancel that waits on a claim sees it committed and
leaves the admission to the loop.

The reaper deletes an ended preview job, or one still `queued` because its caller left,
with its subject row, a minute after the caller's deadline. It never deletes one with a
backend registered. It deletes an expired admission a minute after `expires_at`, compared
with `statement_timestamp()`, unless a job with a registered backend holds it
(`expire_preparations`, `app/services/scientific_admission.py`).
