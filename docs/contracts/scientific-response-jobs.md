# Scientific response jobs

A response job calculates one response result: one response for one run. Example: the
maximum titer of run R-12. This contract covers the trusted pilot plan, response
authoring, recompute, refresh and the jobs. It also covers the reads: the results table,
summary, completion, export, history and the preview of an unsaved response.

The `responses` capability is off by default. `FEATURE_RESPONSES_ENABLED` accepts
`true` or `false`, ignoring case. While it is off, fermPlot refuses response authoring,
recompute, refresh and preview with
`404 capability_unavailable`, and the worker claims no response job. The viewer reads
and the cancellation of a job stay available.

## Trusted pilot plan

The pilot plan lists the metrics and output units that a reviewer approved for response
calculations. fermPlot calculates a response only under an active plan that approves it.

An operator registers a plan with
`make pilot-catalogue CATALOGUE_ARGS='--plan p.json --register --actor NAME'`. The
command validates the reviewed `PilotCataloguePlan` against one bounded catalog snapshot.
It stages a strict global audit entry and stores an immutable registration for each
plan digest and catalog epoch. The registration holds the full inspected catalog digest
and a digest of the catalog rows the plan approves.
An identical plan reuses its registration in the same epoch. `--activate` points the
single control row at the registration. If the active registration changes, the audit
shows the control revision advance by one. The reviewer field records what the operator
asserts. No HTTP route accepts a plan, and no seed installs one.

`PilotCataloguePlan` has schema version 2. Each approval names the metric's
`canonical_unit_id` and an `absent_unit` rule, `withhold` or `adopt_canonical`, and its
rationale says why the rule holds. The plan schema refuses an approval that carries
`dimensionless` with `dimensionless_approval_removed`, naming the approval and the value.
The operator command reports that as an issue and writes nothing. No approval covers a
dimensionless output or rate input basis.

A rate specification with a dimensionless output fails request validation. Authoring
gives `422 response_validation_failed` and preview gives `422 preview_validation_failed`.
Request validation accepts a dimensionless output for other methods and a dimensionless
rate input basis. Authoring refuses either identity with `422 design_validation_failed`
and item code `dimensionless_unsupported`.
Preview gives `422 dimensionless_unsupported` before taking a preparation slot.
Both point to the dimensionless field. The response editor offers no dimensionless output.

A definition that already has a dimensionless specification accepts edits that omit
the specification. Recompute for that definition gives `409` with item code
`metric_not_approved` if the active plan omits the metric.
If the plan approves the metric, the item code is `output_conversion_not_approved`.

The pilot plan is the only place that accepts a missing unit. An approval with
`absent_unit: adopt_canonical` admits observations whose source gave no unit, behind the
mapping gate. No other review admits such an observation to a response job. An
observation without a unit returns after a reprocess of its source under an adopting
approval, or with a unit on the column mapping.

fermPlot reads a registration of schema version 1 as inactive. It stays immutable and in
the audit trail. Admission refuses with `pilot_plan_inactive`, a preview reports no
active plan, and rate activation refuses until an operator activates a schema-2 plan.

Admission needs an active registration with unchanged approved catalog rows. The
approved scope uses the response result's row selection. It includes the metrics, their
unit conversion trees, and the symbols and aliases that can affect lookup. It also includes
species, parts, and the approved rate units and their relations. For paired titers, it
includes the unit trees for the source, partner, and mass concentration reference units.
A change outside that scope leaves the plan current. Approvals must cover the metric and
the exact output identity of each selected version.
A rate approval must match the fit, input basis and output unit. See the
[rate approval units](scientific-unit-evidence.md#rate-approval-units) rule.
Admission refuses a missing rate approval with `rate_not_approved`
and an incompatible rate unit with `rate_unit_incompatible`.
Each job pins the registration id and the plan digest. A job refuses
to publish under a different active registration. The catalog epoch must stay the same
from job admission until the job saves its result. An operator registers and activates
a plan after approved rows change or when the registration has no approved scope digest.

`GET /api/catalogue-status` reports the active plan as `pilot_plan`. It is `none` when
no registration is active. It is `stale` when approved rows change, the registration has
no approved scope digest, or its plan schema is older than the release admits. It is
`current` otherwise. The value is global. The `stale` flag in the same response reports
withheld unit evidence in the workspace.

A retained manifest records the consumed approval in plan identity schema version 2.
Manifests from version 1, with `dimensionless`, stay readable in history and diffs.
Changing an approval's `absent_unit` makes results that used it stale for `plan_changed`.

## Response definitions

`GET` and `PUT /api/experiments/{experiment_id}/responses` follow the design-batch
protocol. The `PUT` needs a scientist, an editable experiment, an `Idempotency-Key` and the
experiment's exact `If-Match`. It validates the whole batch and refuses with pointers to the
items at fault. A malformed body gives `422 response_validation_failed`, and a broken
batch rule gives `design_validation_failed`. An experiment has at most 12 active responses.

`target` requires a target value. `within_range` requires both bounds, with the low bound
less than or equal to the high bound. Only these objectives accept their respective values.
An invalid combination gives `422 design_validation_failed` with the affected field's pointer.
The item codes are `target_value_objective_mismatch`, `range_required`, `range_order`
and `range_objective_mismatch`.

A response keeps a stable identity. Its numerical content is an immutable
`experiment_response_spec_versions` row. The row holds the effective specification,
its digest, the method, the output identity, and the specification's `choices`.
The PUT selects `ScientificSpecV1` or `ScientificSpecV2` by `schema_version`, with
version 1 as the default. Version 1 pins a single metric. Version 2 pins the input
list in `experiment_response_spec_metrics`, including nested closure inputs. Each
reference shares its version's workspace and prevents deletion of its catalog metric.
Version 2 authoring checks input quantity kinds, species and closure formulas. A
refusal names the input in the batch error. An edit to the specification creates the
next version and records changed choices with their origins. The response read exposes
those records with the active version.

The response editor offers every observation, a time interval, a process phase or a window
between events. The region between the selected start and end events includes both endpoints.
Value at an event uses a single event instant.

The editor also authors net formation, yield, growth rate on amounts, element closures, and mass
closures. These specifications require a maximum bracket gap in hours and use the method's fixed
output unit. Mass closures use an independent volume source. The other balances use the run's
volume. The balance method catalog supplies each input
role and its required quantity kind. The metric pickers filter by that quantity
kind and, for a paired role, by the species selected for its partner. A formed
optical density can supply yield's formed input.

For a supplied event instant or either boundary of an event span, response authoring refuses `unique_event_type:v1` with
`422 design_validation_failed` and item code `event_type_selector_retired`, naming
`unique_event_kind:v1`. An unknown catalog code gives `event_kind_unknown`. Explicit
bindings require `event_kind` and give `event_kind_required` when omitted or
`event_kind_mismatch` when it differs from the event's current kind. An event outside
the workspace or the bound run gives a generic 404. Preview applies the same checks
and returns the issue code and pointer directly. Edits that omit the specification
can keep a stored label selector or a stored event binding without a kind.

A batch that changes the experiment advances each affected revision once:

- A label or position edit advances only `record_revision`.
- A change of objective, target, range, primary flag or specification, a new response or
  a retirement also advances `context_revision`.

If an experiment has any active responses, exactly one is primary. Both the batch check and
the database enforce this rule. A scientist retires
a response. An edit of a retired response gives `409 design_validation_failed` with the
item code `response_retired`. A second retirement of the same response changes nothing. No route
deletes a response; only the deletion of its experiment removes it. A response edit never
changes `Run.data_revision`.

A response's `analysis_scale` is `raw` unless the scientist declares `log` when creating
it. It lies outside the specification. An upsert that changes it on an existing response
refuses with `response_scale_immutable` ([experiment effects](study-effects.md#the-experiment-read)).

## Recompute admission

A scientist asks fermPlot to calculate selected responses for selected runs again.
`POST /api/experiments/{experiment_id}/responses/recompute` takes unique, ordered
`run_ids` (1 to 512) and active `spec_version_ids` (1 to 12), so at most 6,144 pairs. A
body outside those bounds gives `422 response_validation_failed`. Recompute and refresh
accept both specification versions.

For a new command, send an [idempotency key](conventions.md#idempotency-keys-2026-11-22)
in `Idempotency-Key` and the experiment's exact ETag in `If-Match`.

Unknown or foreign runs and versions give a generic 404 before the permission check and
before replay. Admission stops at the first other selection fault. It gives
`409 selection_ineligible` with the pointer and the code of that item:

- `run_archived`: the run is `archived`;
- `run_not_in_study`: the run is neither a member nor a current reference run of the experiment;
- `response_retired` or `response_version_stale`: the version is not the newest version
  of an active response;
- a plan refusal code: the active plan does not approve the selected specification.

For a balance, every named input needs a metric approval. A missing approval gives
`metric_not_approved` at `/spec_version_ids/{index}/inputs/{input_key}`. The run's declared
channels used by that balance also need approvals. A missing one gives
`run_fact_metric_unapproved` at `/run_ids/{index}/inputs/{input_key}`.

The experiment must be editable (`409 experiment_not_editable`). Without an active current plan
the command refuses with `pilot_plan_inactive` or `pilot_plan_stale`. The stale refusal
lists the table and primary key of each added, removed or changed row in `changed_rows`.
Registrations without an approved scope give `reason: registration_required`. A plan
switch during admission refuses with `pilot_plan_changed`.
If the catalog changes during admission, fermPlot gives
`409 scientific_catalogue_changed` with `Retry-After: 1` and saves no batch, jobs or receipt.

Under the workspace control lock, admission skips a pair whose matching dependency job is
`queued` or `running`, whatever the command key. It queues a pair whose matching job is
terminal or that has none, so recompute still replaces `succeeded`, `failed` and
`cancelled` work. Only queued pairs count against the queue. A workspace holds at most
500 queued response jobs. A request that does not fit refuses whole with
`queue_capacity_exceeded` and the queued, available and requested counts.

Success is a reference-only `202` receipt that names the immutable batch. The batch
records how many jobs it queued, `0` when every selected pair has a live job. The receipt
does not list skipped pairs. Replay of the same request with its original `If-Match`
returns the receipt even if that ETag is now stale.

Each response job stores the request hash, the method implementation digest and the plan
registration. New jobs also store dependency pins. The job row stores the initiating
credential that the shared authority helper read. The database keeps all of these immutable.

## System refresh

System refresh accepts the same bounded run and spec version selection as explicit
recompute, plus a cause identifying the triggering change. It runs under the
experiment lock in planned, active and completed experiments. It skips archived and
legacy experiments, archived runs, removed references and retired responses.

The system queues only cells with a published result that is stale for
`method_changed`, `resolver_changed`, `catalogue_changed`, `plan_changed` or
`run_changed`. The result must use the newest spec version of its response and the
active plan must admit that version. The system skips cells with `spec_changed` and
pairs with a matching live or canceled job.

The same retry rules apply in editable and completed experiments. The system retries
a matching system job when its authority or capability returns. It also retries
worker interruptions, contention, `fence_missing` and `publication_fence_failed`.
A storage refusal qualifies when its reason identifies contention, a lost or reused
reservation, or a file or source change. Other failures, including input limits,
deadlines and internal errors, wait for a person's retry or changed inputs.

Each system job gets one claim. The system spends up to three attempts per pair for
the same inputs. A worker stop, expired lease, lost lease or worker implementation
mismatch spends no attempt.
Changed inputs start a new budget.

The receipt key includes the cause, selection and each eligible pair's current
dependencies. For each pair it also includes a matching live job from a person or
the most recent matching failed system job. The end of the person's job or a new
system failure lets the system check the pair again with the same cause.

## System recompute

The worker checks the generation at startup and every 30 seconds. The generation
tracks the scalar evaluator and resolver versions and each balance implementation version.
It also tracks the catalogue epoch and active plan registration and digest. Committed catalogue or
plan changes also wake it. When this generation changes, the worker scans active
workspaces for existing results eligible for system refresh. A data edit can make a
result eligible at the next generation change. A worker with an older implementation
than either checkpoint leaves the work to the newer worker.

The worker submits the stale cells through `experiment.responses.system_refresh` for
their owning experiments. Each command records a system receipt and audit entry.
The workspace admission lock keeps the system's queued jobs within both the
200-place system share and the 500-place response queue. Work that does not fit
waits for the next check.

Recompute settles when the generation has no queued or running system job and
no eligible stale cell remains. The worker counts stale cells with terminal jobs
it cannot retry as failed and settles without them. A catalogue write that touches
no result inputs can trigger a check that settles with zero admissions. An unavailable
plan blocks stale cells that need it. A disabled responses capability or inactive
system identity blocks recompute until the condition clears. `GET /api/catalogue-status`
reports recompute status, generation and blocked reason, plus the caller's active
workspace counts from the last check.

## Automatic refresh

When a scientist opens an editable analysis, the screen may ask for a bounded refresh
through `POST /api/experiments/{experiment_id}/responses/refresh`. Reads stay read-only;
the refresh is a separate scientist command. It keeps the command, visibility,
capability, idempotency and experiment precondition rules of recompute.
A person's refresh of a completed experiment gives `409 experiment_not_editable`.
In a completed experiment, the matrix shows the matching system job's refresh
state and labels the cell `Recomputing` while that job runs.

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
`response_jobs` row, its subject, with the same id.

The subject is immutable, except that the job sets its result references once. Deferred
triggers on both tables keep a job `succeeded` exactly when its subject names a result
(`trg_response_jobs_outcome`, `trg_jobs_response_outcome`). The state moves are the jobs
contract's.

`GET /api/experiments/{experiment_id}/response-jobs` and `GET /api/response-jobs/{job_id}`
return the state (`queued`, `running`, `succeeded`, `failed` or `cancelled`), the closed
failure code, the attempt count, the control revision, the cancellation and the result
references. Host, process, backend, token and credential identity never leave the
database. The job ETag is `"response_job:<id>:<control_revision>"`. The control revision
advances once when an update changes state, records a cancel request or does both.
Heartbeats leave it unchanged.

`POST /api/response-jobs/{job_id}/cancel` needs that ETag (`428` without it, `412` when it
differs). The [shared key](conventions.md#idempotency-keys-2026-11-22) is optional. A queued job
becomes `cancelled` at once. A running job records the request, so its next heartbeat
and its publishing transaction refuse. A
terminal job, or one with a cancel request, gives a successful reference-only no-op
without an audit entry.

Cancellation is the one response command that runs while the `responses` capability is
off. `response_job.cancel` is in `UNGATED_OPERATIONS` (`app/services/command_receipts.py`).
It keeps scientist authority, visibility, receipt replay, the precondition, the deadline
and the final credential check. The measurement curation commands also run ungated.
They keep live authority, visibility, replay, the deadline and credential checks.
They accept requests without an `If-Match` header. A command outside
`UNGATED_OPERATIONS` must name a capability. While the capability is off, the worker claims no response
job, and queued jobs wait.

A worker claims a job at most three times. The response SQL and wall deadlines default to
300 s and 600 s. Only `lease_expired`, `worker_stopped` and `busy_contention` can retry.
A workspace has two response [execution slots](jobs.md#slots).

## Execution

The jobs contract defines the [worker loop](jobs.md#the-worker-loop) and job
[recovery](jobs.md#reaping). The [runtime guide](../ops/response-runtime.md#recovery)
explains how to diagnose a lost claim and lists the
[worker settings](../ops/response-runtime.md#what-it-needs).

The wall deadline alone bounds pure calculation after the science connection closes.
A lock timeout while the worker saves the result ends the attempt with `busy_contention`.

## Publishing a result

A cell of the experiment's results table is one response for one run. A cell gets a pointer
(`experiment_response_results`) when a job first makes a result current. The pointer
names the result that the table shows.

The job commits the retained result, its success and the RUN and RESPONSE_JOB audit
entries together. When the job can move the pointer, it commits that change in the same
transaction. Before the commit it rechecks authority, capability, session, run revision,
catalog epoch and plan.

Before calculation the worker checks the pinned evaluator and any pinned resolver.
A balance pins its own method digest and the balance resolver digest. It publishes a
version 2 input manifest and a balance result with the recorded choices. A scientific
refusal such as overlapping acquisitions of the broth-weight channel publishes a
withheld outcome identifying the channel and first overlapping time.
A mismatch refuses the job with `implementation_changed`. Before publishing it checks
the prepared run revision, catalog epoch and resolver for jobs with admission dependency
pins. Older jobs without those pins keep that admission data absent.

`finish` names the claim's lease token. It refuses a lost, lapsed or cancelled claim. Thus
an owner that lost its claim, or whose body outlived its lease, publishes nothing. A
retired response refuses with `response_retired`, a newer version with
`spec_version_stale` and a different plan with `plan_changed`.

A job can create or move the pointer in a planned or active experiment.
Only a job with the system credential can do so in a completed experiment.
The database checks the experiment status and job credential on pointer insert and
update. The job also needs the newest version, the current plan, matching run and
catalog generations and current membership. A person's job that finishes after
completion can succeed and retain its result in history. The table keeps the previous
pointer, if it has one.

The worker sets the pointer's `published_at` from the database clock after
it checks that the job can publish. The database trigger refuses a move to an older version, data
revision, catalog epoch or `published_at`. Between jobs with the same dependency digest,
it refuses a move to an earlier admission.

An earlier admission with other dependencies may replace the pointer under two
conditions. Its job is `running` or `succeeded`, and the pointer names the active plan
(`fermplot_order_response_results`). Example: a scientist switches the plan away and back
while the job runs. A valid older result stays in history with a `succeeded` job. A failed
refresh leaves the earlier pointer. Completion pins, report edition pins and earlier executions never
change. Admission order is the job's `enqueue_order`, never a transaction start time.

When a pointer moves within the same spec version, the worker compares the outcome,
reason and exact retained value. If any differ, it appends an immutable value change in
the same transaction. The row records both outcomes, job and result identities, the
release tag and the time. Each changed evaluator or resolver digest gives `release`.
A changed result catalogue digest gives `catalogue`, a changed approval digest gives
`plan`, and a changed run data revision gives `data`. A change can have several causes.
The worker refuses to move the pointer when the outcomes differ under identical pins.
It writes no change for a first result, a new spec version or an equal outcome, reason and value.
Deleting the experiment deletes its change records by cascade.

Each audit entry that a job writes carries `request_id` `worker:<job id>`. It also carries
the job's `principal_id` and `receipt_id`: the principal and the command receipt that
queued it. This covers the RUN and RESPONSE_JOB entries of publishing and the entry of
each settled attempt.

## Closed failure codes

`ResponseFailureCode` (`core/response_job_status.py`) lists every code that a response job
fails with. The API returns `failure_code` as that closed set.
`docs/ops/response-runtime.md` gives the meaning of each code and whether it retries. The
worker translates recognized exceptions to their response failure codes. An undeclared
refusal or an unhandled exception becomes `internal_error`. The loop's own codes (`cancelled`, `lease_lost`,
`lease_expired`, `deadline_exceeded`, `worker_stopped`) are in the set.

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
reuse detection or deactivation before the job publishes refuses both kinds of job with
`authority_revoked`. For deferred work that used an API key, fermPlot checks its live
hash. A delegated caller can prepare an artifact inline. Delegated credentials cannot
queue an artifact, recompute or refresh.

Refresh, reads, command admission and deferred work all use the same predicate. A family
past its lifetime refuses however recently it rotated. Each path gives its refusal for a
family past the refresh window:

- refresh: `401 invalid_refresh_token`;
- a read: the `401` of an expired access token;
- a command: `401 credential_revoked`;
- deferred work: revoked authority.

A session lifetime shorter than the refresh lifetime ends each session at that age, because the shorter bound decides.

Session timestamps and checks use the database clock at the statement that reads it.
This includes rotation grace and the demo session cap. A late check refuses a family
that lapsed after the transaction began. Natural expiry makes the family unusable.
The session purge deletes expired families.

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

The results table of an experiment shows one row for each run and one column for each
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

An active version 2 definition follows the same freshness and refresh states as version 1.
Its published cell carries a balance result, including the input and refusal evidence.

A cell is current when it consumed the active specification, version and method and
resolver implementations and the current run data revision. Its catalogue and approval
digests must match the [current content of the inputs it used](scientific-specifications.md#response-result-input-digests).
Earlier results without digests read as `catalogue_changed` until recomputed.
`stale_reasons` (`services/response_dependencies.py`) is the one comparison. A saved table or KPI
artifact judges its cells with it ([artifacts](artifacts.md)). An experiment context or name
edit never makes an unchanged number stale.

Reclassifying a run event advances the run's data revision and marks its published
cells stale with `run_changed`. Recomputing an explicit event window whose bound event
has another kind publishes a current `missing` result with `event_kind_mismatch`.

The immutable scalar outcome and the frozen labels of the consumed output and
acquisition stay separate from freshness and from the latest job state. A retained
payload that fermPlot cannot use shows as unavailable, never as a `missing` response
result. This read does not verify file integrity.

The matrix projects `non_default_choices` from the published manifest as a list
of keys. Cells omit the field when the manifest has no override. Response history
returns the complete records.

The live matrix returns the latest recorded `value_change` for each cell that has one.
The Changed mark gives both recorded outcomes, the causes and the date. An equal
re-evaluation leaves the mark in place. Earlier frozen payloads omit the field.

Prepared cells, history entries and released previews carry `rate_interval`, the
[derived rate interval](scientific-specifications.md#windowed-rates-and-separate-input-basis-2026-09-19)
alongside the scalar outcome.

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
and unplanned rows keep their own state and never take factor values from the home experiment.
Each recorded value in a live row carries the open binding's `binding_id`. New matrix
exports, saved response tables and completion matrices retain it with the value.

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
decimal spelling of its serialized value. The filter puts every candidate in one of three
classes: matched, evaluated without a match, or not evaluable. A missing factor version
or a stale, unavailable, uncomputed, or nonnumeric response is not evaluable. A reference
run with a current numeric response can match. The screen labels the filter "Table only".

A treatment is a set of rows that share membership, sample role, design role and block
label. They also share the replicate group label, or its absence, and every factor value
of the selected source. A factor value comprises the factor id, the factor version id, the
numeric or categorical value, the unit id and the dimensionless flag. Hidden columns
count too. fermPlot orders the factor values of a treatment by factor id and factor
version id before it derives the identity. Equal decimals in different spellings are the
same value. Different blocks,
roles or non-null replicate groups never merge, and a missing replicate group differs from
any group. The table shows declared replicate kind and makes no claim of statistical
independence. The prepared payload and matrix CSV also carry placement. Each of these rows
forms its own group with an ID derived from the selected source and the run UUID:

- an unplanned row;
- a row with no factor assignments from the selected source;
- a row that lacks a value for a factor that the selected source uses anywhere in the
  cohort before the filter.

With grouping on, two runs without assignments appear as two individual groups.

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
count, zero included. With a value filter, `filter_coverage` also counts all evaluated
runs, including comparisons that failed the condition, and all not-evaluable runs
before paging. Each exclusion names the run and gives the missing factor version or
the available response evidence, including freshness causes and retained outcome
reasons. The Results view links to the excluded runs and opens response history for
response filter exclusions. It distinguishes an empty scope, a scope with no evaluable
runs, and an evaluated scope with zero matches.
`resolved_run_ids` holds the whole matching order on a complete cohort. On an
incomplete page it names that page only, and `filtered_runs` is null. A change of
selection resets the offset to zero.

Without `factor_version_ids` the table uses the default columns, and `[]` hides factor
columns. The GET routes take a JSON UUID array in `factor_version_ids`, up to 65,536
characters. They take JSON objects in `sort` and `value_filter`, up to 512 characters
each. Native scientific queries take the arrays and objects directly.

Route validation, frontend validation, the request state, `TableQuery`, and both matrix
exports keep the same controls, resolved identities, counts, and grouping. Saved tables
and matrix exports include the selected page of matches and the full filter coverage.
Matrix CSV puts the counts on the selection row and emits
one `filter_exclusion` row per not-evaluable run. Summary requests omit the table's
factor columns, factor source, filter, grouping and sort. The summary keeps its own
factor selection and eligibility.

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
run that moved away and is no current reference, give a generic 404. Discovery uses the
reference membership in the selected experiment and leaves out the home experiment's factor values.

Each page has `total` for the whole filtered scope, `limit` (default 50, at most 200),
`offset` and `selection_mode`. The optional unique `ids` (1 to 200) returns the whole
selected set in the given order and needs offset zero. A missing or foreign id gives a
generic 404, and `total` still describes the whole filtered scope.

- Runs sort by name, then UUID. Acquisitions and phases sort by UUID. Events sort by
  timestamp, nulls last, then UUID.
- Filters include a bounded literal search on run name or acquisition label and a filter
  by acquisition source kind. Event filters match the whole trimmed type, ignoring case.
  Phase filters match the exact type.
- Each page includes the experiment's record and context revisions. A child page also includes
  the run's data revision and its home or reference identity.

An acquisition row records an identity. It claims nothing about metric, quality, unit or
scientific eligibility. The page shows the known native-origin fields and the declared
instrument, channel and technical replicate labels as stored. Each event row includes
its catalog kind beside its source label. An event can lack an
instant, and a phase bound can be open or tied to an event. The read uses no chart points,
observations, calculated durations, metadata blobs, event resolution, file walks or
evaluator.

The query checks the total selected metadata size against 256 KiB.
The serialized page obeys the same limit (`413 response_input_metadata_too_large`). The
scientific snapshot deadlines apply. Successful reads and route refusals use
`Cache-Control: private, no-store`. An out-of-bounds `offset` uses the standard
`422` validation response without that header.

`GET /api/metric-types/selected` resolves 1 to 12 unique, ordered global metric UUIDs
for a signed-in caller. It returns each compact label, the active and review flags and
the catalog epoch, or `404 metric_not_found`. A browse filter on activity or review never
hides a saved selection, and `is_reviewed` grants no pilot-plan approval. The
`/metrics/{code}` route still accepts the literal metric code `selected`.

## Descriptive prepared summaries

`GET /api/experiments/{experiment_id}/summary` shows, for each response, the counts,
statistics and ranks of the runs that it can compare. It reads the same complete,
bounded prepared snapshot as the table. It never runs a method or reads observations. It
pages members after all exclusions, statistics and ranks. It refuses an incomplete
cohort.

Each selected run counts once in the candidate count of a response. The first matching
exclusion applies (`summary_exclusion`, `services/study_summary.py`). The order is:
reference run, `archived`, unplanned, blank or unclassified role, not current, not a
value. The response and each declared block report these disjoint counts. An empty
eligible block stays visible. Planned units without a run stay a separate count. An
eligible run is a current value for a treatment or control run of the home experiment.
Replicate declarations show without a claim of independence.

Each response's `overall` entry reports the run count, minimum, median, maximum and
arithmetic mean over eligible runs across all blocks, including unblocked runs. Each
declared block and the unblocked cohort report these statistics separately. Every entry reports
the same statistics for its treatment and control runs and, for a within-range objective,
inclusive range counts. The overall mean gives each eligible run equal weight.
fermPlot does not adjust values by the controls of another block.

Maximize and minimize rank current values. Target ranks the exact absolute distance from
the decimal target. Equal scores share a dense rank; UUID orders ties for display only.
The ranking spans the whole eligible cohort and keeps each run's block. Within-range and
descriptive objectives have no rank. The summary describes recorded runs. It claims no
causal effect and no statistical significance.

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

The Results Summary opens on planned values, grouped by the first active factor in design
order and colored by the second active factor when present. A study without active factors
opens ungrouped.

A primary summary factor adds `plot.points` to each response. The list is complete and
unpaged, from the same loop and snapshot as the statistics and the member page. Each
eligible run appears once, ordered by UUID, with its unchanged value and its execution,
result and input-manifest pins. Member rank, offset and limit never restrict or reorder the points.
The answer's run context supplies names, blocks, roles and replicate labels. A plot never
joins separately paged table or member answers. Without a primary factor, `plot` is null.

`second_factor_id` selects a second, distinct factor. It needs `factor_id` and uses the
same `condition_kind`. fermPlot resolves both factors in the visible experiment; an unknown or
hidden factor gives a generic 404. Each point keeps each selected factor's version, label,
exact numeric string or categorical value, unit and dimensionless flag. A missing value
is null, also for recorded values, and never takes the planned value. A point without a
primary value stays eligible, and the plot shows it in a labeled missing-value strip,
never at zero.

The plot places numeric factors on a numeric axis and categorical factors in columns, and
keeps incompatible primary versions apart. Numeric axes extend to round tick marks.
Each declared block, and the unblocked runs, form a facet. The second factor's color shows
its levels in the same facet. One dot is one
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

When a scientist completes an experiment, the completion snapshot freezes the response results
through `prepare_study`. It covers every home run, every current reference run and every
active response, up to twelve (`prepared_responses_over_capacity` above that). Its
response manifest keeps the complete detached table and the response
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

The context and the frozen table must consume the same epoch, and a changed plan refuses
with `completion_plan_changed`. Completion and changes to the published result serialize
on the experiment. Completion reads no observations and writes no job or execution. The snapshot, its pins,
the change, the audit entry and the receipt commit or roll back together.

`experiment_completion_scalar_pins` keeps the immutable link between snapshot, run,
response, specification, execution, result and input manifest. Composite foreign keys and
a deferred check against the whole manifest keep it. The database admits pins only while
the server writes that snapshot. A pointer id never serves as a lasting identity. A snapshot keeps the 8 MiB context and 16 MiB
response-manifest limits, and the frozen table obeys its 5 MiB limit.

The snapshot list returns metadata only. The detail returns the typed response
manifest and a scalar-pin page. `pin_limit` defaults to 50 and accepts 1 to 200.
`pin_offset` selects where the page starts.

## Prepared and frozen scalar exports

The experiment export takes `representation=matrix` beside its default design export. JSON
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

`GET /api/analysis-runs` and `GET /api/analysis-runs/{analysis_run_id}` label retained scalar
results with the input metric name and output unit from the execution's manifest. They
include the current experiment name and response label when a response job links the
execution to a study. `group_responses=true` on the list returns the newest execution
for each run and stable response ID, with a count of earlier executions. `older_than`
lists the earlier executions of the run and response identified by that analysis run ID.
Both modes apply the list's offset and limit after selecting the matching executions.

`GET /api/experiments/{experiment_id}/responses/{response_id}/history` and `/diff` show a
viewer the earlier results of one cell and compare two of them. They read the immutable
links between job, execution, result and manifest, in the same workspace. A foreign or
mixed nested id gives a generic 404. The comparison shows scientific evidence, including
the window proof, apart from incidental execution and build identifiers. fermPlot reads
supported older formats and uses the retained evidence for each entry. The entry's
`science.choices` contains the records from its retained manifest. Older manifests
without choices omit the field. History uses current
dependencies only to label the result the pointer names. A history page or diff with
unreadable or inconsistent selected evidence fails whole with
`409 response_history_unavailable` and `Cache-Control: private, no-store`.
History returns 20 entries by default and at most 100 on a page.
History and diff check the size of the selected
data before they load it, and they cap the serialized answer at 5 MiB. Above either
limit they give `413 response_history_too_large`.

The entry whose result the cell's pointer names carries `publication`. Its
`freshness_reasons` are those that `stale_reasons` gives the table's cell. Every other
entry has `publication` null. A published result is current only when it has no reason.
An entry that produced a recorded change carries `value_change` even after a later
execution takes the pointer.

## Unsaved-definition preview

`POST /api/experiments/{experiment_id}/responses/preview` calculates an unsaved
`ScientificSpecV1` for one selected run and publishes nothing. A scientist sees the value
before saving the response. It takes no receipt, no `If-Match` and makes no version.
The `preview` job holds a null receipt ID. Its subject `response_previews` shares the
job ID and holds the queued request and bounded payload.

For a version 2 request the same route returns `200` with the resolved input snapshot
and a `RetainedBalanceResult` with the evaluator's outcome and evidence. The preview
uses the same result schema as a published balance and publishes nothing.

The caller needs scientist authority, the `responses` capability and visibility of every
nested object. The route resolves each run that the request or an acquisition, phase or
event binding names, in the experiment and workspace, before any role detail. Each bound object
must belong to its bound run. The plan is the server's active registration; the request
cannot choose one.

### Budget

The preview has these limits:

- ten seconds in total from admission, for dispatch, the capped count, source hashing,
  extraction, calculation and the release of the output;
- five seconds for each SQL statement of the scientific snapshot, and at most 250 ms of
  wait for a lock there;
- 1,000,000 eligible input rows, a 5 MiB payload and a 64 KiB request;
- one attempt, with no retry.

Admission fixes the preview deadline at the slot's expiry. A heartbeat renews the
claim's lease, leaving the preview deadline unchanged.

The admission transaction waits at most 2,000 ms for a lock, under a 5,000 ms transaction
total. It waits on the workspace control row, which a recompute holds inside its own
command. A wait that runs out answers `503 {"code": "preview_busy"}` with `Retry-After: 1`
and writes nothing. A preview above any limit gets a structured refusal.

### Calculation

The preview and the retained calculation run one shared streaming core. The retained path
attaches its chunk writer and keeps every observation and provenance record. The preview
attaches none and keeps only the bounded source evidence of the same checks. Selection,
eligibility, acquisition choice, window resolution, unit identity, source integrity and
all six scalar methods use the same path. Thus a preview and a retained result from the
same specification and input snapshot agree.

A preview that a worker claims after its deadline refuses with
`preview_deadline_exceeded` and calculates nothing.

Before calculating, the worker rechecks the initiating scientist's live authority, the
capability and the plan registration. It checks the digest of the whole accepted request,
including the selected run. A digest mismatch gives `preview_context_changed`.
The worker uses the earlier of the caller's deadline and the claim's wall deadline.
It measures the remaining time against the database clock.

The body publishes in one transaction. It locks the job under the claim's lease token,
stores the payload on the subject row and ends the job `succeeded`. A claim that lost its
lease, ran out, passed its deadline or saw a cancellation stores nothing. The database
accepts a payload only while the job is `running`, and keeps every other column of the
subject row fixed.

### The route's wait and release

The route admits and commits, then waits for the job until the preview's `deadline_at`.
It measures the remaining time against the database clock. Release has only the time
left in that budget. Release and cancellation wait up to 250 ms for locks.
If the job has no terminal outcome at the stop time, the route asks to cancel it.
It gives `504 preview_deadline_exceeded` if cancellation finds that a worker claimed
the job. If cancellation learns that a worker claimed the job and the commit times out,
the route still gives `504`. A queued job or a job the cleanup removed gives
`503 preview_runtime_unavailable`. A timeout before cancellation learns that a worker
claimed the job gives the same `503`.

A job that the queue or the loop ended maps to a preview code:

- `cancelled` gives `preview_cancelled`;
- `deadline_exceeded` gives `preview_deadline_exceeded`;
- `lease_expired` and `lease_lost` give `preview_runtime_unavailable`;
- `internal_error` gives `preview_internal_error`.

A code that the body gave the job is the preview's code.

The route checks for disconnect before polling the job. A disconnect or busy poll prompts
a cancellation request. A committed cancellation clears any stored payload. If the
cancellation times out, the caller still gets the refusal and the job keeps its state
and any payload. If a poll finds a prepared result after the stop time, the route gives
`504 preview_deadline_exceeded` before taking the payload.

Release hands over a payload at most once. A committed release clears it even if release
withholds it. A transaction timeout rolls back the clear. Release withholds the payload
while the job has a backend registered. It checks the
capability, the caller's live authority, the plan and the credential again. The caller
must be the principal that asked, in its workspace. Thus a revoked, expired, replanned or
unproven request never receives private scientific output.

### Slot occupancy

Previews use the [shared preparation limits](scientific-queries.md#shared-interactive-preparation-admission-2026-09-06)
across preparation types. A principal's limits span workspaces. Exceeding a limit gives
`429` with its code, scope and limit.

fermPlot uses the database clock for admission counts and timestamps, including early
release. For the clock decision, see [Declared status moves](../adr/0010-declared-status-moves.md).

Cancellation of a queued preview frees its slot in the same transaction. A claimed preview
frees its slot when it settles with no backend still registered. The reaper frees a slot
when it confirms a registered backend is gone. An unfinished
admission stops counting five seconds after its deadline unless a backend is still registered.

The cleanup deletes ended and still-queued preview jobs and their subjects more than a minute
after their deadline. It also deletes admissions more than a minute past expiry. It keeps
jobs and admissions that still have a registered backend.
