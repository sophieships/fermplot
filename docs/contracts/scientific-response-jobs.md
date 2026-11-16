# Scientific response jobs

Decision: 2026-09-05. This contract covers trusted pilot-plan registration, response
definition authoring, explicit all-or-nothing recompute admission, contained execution
attempts and the conditional current-result pointer. Prepared matrix/summary reads and
completion scalar pins are the next increment. Nothing here activates a response UI or
claims measured production capacity; the responses capability stays unregistered in the
build until the retained-execution integration is proven.

## Trusted pilot plan

`make pilot-catalogue CATALOGUE_ARGS='--plan p.json --register --actor NAME'` validates a
reviewed `PilotCataloguePlan` against one bounded catalogue snapshot, fences the shared
epoch last, stages a strict global audit and stores the immutable registration with its
plan digest, inspected catalogue digest and epoch. `--activate` additionally points the
singleton control row at it and advances its control revision by exactly one. Identical
plans reuse their registration. The reviewer field is a recorded assertion; no HTTP route
accepts a plan and no seed installs one.

Admission requires an active registration whose pinned epoch is current and whose
approvals cover each selected version's metric and exact output identity. The registration
is re-read under a shared lock and the epoch fenced immediately before admission commits.
Each job pins the registration ID and plan digest; publication refuses a different active
registration. A catalogue change stales every registration until a fresh review is
registered and activated.

## Response definitions

`GET`/`PUT /api/experiments/{experiment_id}/responses` follow the design-batch protocol:
scientist, editable parent, `Idempotency-Key`, exact experiment `If-Match`, whole-batch
validation with `response_validation_failed` pointers, at most 12 active responses. A
response keeps a stable identity; its numerical content is an immutable
`experiment_response_spec_versions` row holding the effective `ScientificSpecV1`, its
digest, method, metric and output identity. A changed spec creates the next version;
label or position edits advance only `record_revision`; objective, target/range, primary
flag, retirement, creation and spec changes advance `context_revision` once per batch.
Among active responses exactly one is primary, enforced by a deferred database trigger
as well as the batch check. Used definitions retire; the experiment cascade is the only
deletion. `Run.data_revision` never changes. A response's `analysis_scale`, `raw` unless
declared `log`, is set when it is created and lies outside the spec; an upsert that changes
it on an existing response is refused with `response_scale_immutable`
([study effects](study-effects.md#the-study-read)).

## Recompute admission

`POST /api/experiments/{experiment_id}/responses/recompute` takes explicit unique ordered
`run_ids` (1–512) and active `spec_version_ids` (1–12), at most 6,144 pairs. Unknown or
foreign runs and versions are a generic 404 before permission and replay; archived runs,
runs outside the study's current home/reference membership, retired responses, stale
versions and unapproved output identities are 409 `selection_ineligible` with pointers.
The transaction order is command key → live authority → workspace control row →
Experiment → selected Runs (key share) → response definitions (share) → batch/jobs →
active plan (share) → catalogue epoch fence → strict audit. Queue capacity (500 queued
per workspace) is checked under the control lock for the whole request; a request that
does not fit is refused with `queue_capacity_exceeded` and the queued/available/requested
counts, and nothing is queued. Success is a reference-only 202 receipt naming the immutable
batch; replay returns it before a now-stale `If-Match`. Every job stores the request hash,
pinned method implementation digest, plan registration and the initiating credential
identity from the shared authority helper; those fields are immutable in the database.

## Jobs, attempts and cancellation

`GET /api/experiments/{experiment_id}/response-jobs` and `GET /api/response-jobs/{job_id}`
return state (`queued|running|succeeded|failed|cancelled`), closed failure code, attempt
count, control revision, cancellation and result references only. Host, process, backend,
token and credential identity never leave the database. The job ETag is
`"response_job:<id>:<control_revision>"`; the control revision advances by exactly one per
state change and heartbeats do not touch it.

`POST /api/response-jobs/{job_id}/cancel` requires that ETag (428/412) and the shared key.
It is the one control command that runs with the responses capability disabled. A queued
job becomes cancelled at once; a running job records the request on its job and attempt so
the next heartbeat and the publication fence refuse. A terminal or already-cancelling job
returns a successful reference-only no-op without audit.

Attempts are distinct rows: token, service instance, kernel boot id, PID namespace,
the worker's PID and start ticks, absolute SQL (300 s) and wall
(600 s) deadlines from the claim, a renewable lease (120 s, heartbeat 20 s) and the
registered scientific backend PID, start time and application name. At most three attempts;
only `supervisor_lost`, `lease_expired`, `busy_contention` and `catalogue_changed` retry.
Execution occupancy is the number of unreleased attempts (at most two per workspace, one
per job thread); an attempt is released only once its job body has returned, or once its
lease or deadline has lapsed and no job thread of the releasing worker is running it.
Clearing the backend registration is not exit evidence.

## Contained execution

A job thread in the worker (`workers/job_threads.py`) claims under the workspace control
row, recording the worker's own identity, and calls the job body in the worker process. A
watch thread (`workers/job_watch.py`) heartbeats on its own connection. When the lease, a
cancellation or a stopping worker refuses work, it sets the body's stop event and cancels
the registered backend's running statement, then, while the body runs on, terminates that
backend every 5 s until its absence is confirmed; the body's guard refuses at its next
checkpoint and the body returns its outcome. A body still running at its wall deadline
plus 5 s ends the worker process with exit code 70; that timer is separate from the
heartbeat, so a heartbeat blocked on its connection does not delay it. When the body
returns, the thread terminates the registered backend by PID, start time and application
name, proves it absent and finalises the attempt with its exit confirmed. The worker's
reaper thread finalises an attempt from any host or namespace once its lease or deadline
has lapsed, except those its own job threads are running. Until then a cancelled or
finished attempt is left to the worker that claimed it, and a child PID recorded by
another runtime is never probed. A lapsed lease means the owner stopped renewing, and the
publication fence refuses any owner whose lease or deadline has lapsed, so a body that
outlives its lapsed lease in another worker publishes nothing.

Publication runs in the job body: retained file exclusion → live authority, capacity, budget
and reservation (retained-execution service) → Experiment (share) → sources, uploads and
Run (service) → response (share), job and attempt (update), active plan (share) → catalogue
fence, manifest graph, execution, result and RUN audit (service) → conditional pointer, job
state and RESPONSE_JOB audit → capability and signed-expiry recheck → zero-row token, lease,
cancellation and deadline fence → commit. The pointer advances only for the latest version,
the current plan, a matching run/catalogue generation and current membership, and the
database refuses moving it to an older version, run revision or epoch. A valid older
computation stays history with a succeeded job.

## Containment and publication amendment (2026-09-05)

Publication finishes an attempt without claiming process exit. Release requires both
the job body's return (or its worker's loss) and confirmed absence of the matching
registered backend. Until both
are proven, its backend identity and physical occupancy remain available to recovery.
Sending a cancellation or termination signal is not absence proof; termination waits for
PostgreSQL to confirm exit. Finalisation locks Job before the exact Attempt (id and token),
and a stale owner cannot alter a replacement. Retryable work requeues only after release.

The existing current pointer is locked during the guard's pre-audit phase, after Job and
Attempt and before active plan. Post-audit pointer publication touches only those locked
rows or inserts with already-locked parents. Plan registration with activation locks its
active-plan row before the catalogue fence and strict audit. Preparation admission locks
the principal before the workspace control row because principal limits span workspaces.

Final atomic lease and wall predicates, including heartbeats, use database wall time
(`clock_timestamp()`), preserving the original deadlines across lock waits. While a science
backend is registered, its original SQL deadline applies at checkpoints and through
independent matching-backend cancellation and termination. Pure computation after the
science connection closes remains governed by the original wall deadline.

The public command executor requires a capability. The explicit response cancellation
entry point accepts only `response_job.cancel` and preserves scientist authority,
visibility, receipt replay, precondition, deadline and final credential checks while the
responses capability is disabled.


## Prepared matrix amendment (2026-09-05)

`GET /api/experiments/{experiment_id}/matrix` returns a detached coherent prepared
study page for viewers with private/no-store. `run_ids` optionally selects ordered
members; `reference_run_ids` explicitly opts into at most 12 labeled references,
including removed historical references whose state stays explicit. `response_ids`
selects at most 12 active responses in supplied order; omission selects the first four
in definition order. Page defaults to 50, maximum 200. `sort_response_id` must name a
selected column; `direction=asc|desc` orders current finite values only, nulls last,
then UUID. Without value sorting explicit runs retain supplied order; otherwise UUID
orders rows.

The shared `prepare_study` projection resolves the entire selected supported cohort
before matrix paging. `resolved_run_ids` identifies that ordered cohort, `totals` reports
complete disjoint role/block/archive/membership groups, and `unexecuted_units` counts
active empty planned units separately. No empty unit manufactures a Run. Numerical
freshness compares active spec/version/method implementation, Run revision, catalogue
epoch and active plan ID/digest; study context or name edits never stale unchanged
numbers. An immutable scalar outcome and frozen consumed output/acquisition labels
remain separate from freshness and the latest operational job state. Unusable retained
payload is unavailable, not a fabricated missing scientific result. File integrity is
not verified by this read.

A complete selected cohort is supported up to 500 home runs and 12 references. Larger
legacy cohorts retain bounded UUID pages with `over_capacity=true` and
`cohort_complete=false`; their `resolved_run_ids` names the returned page, never the
whole cohort. Complete operations and value sorting refuse with
`409 prepared_cohort_over_capacity` on unsupported cohorts. The projection and its
selected database payloads have a 5 MiB budget; excess returns
`413 prepared_payload_too_large`. Existing scientific read statement, lock and total
transaction deadlines also bound the counts and queries. Summary, completion pins
and scalar exports are separate consumers, not implemented by this amendment.

## Response-input metadata discovery amendment (2026-09-05)

Response authoring discovers recorded metadata through viewer-scoped
`GET /experiments/{experiment_id}/response-input-runs` and its
`/{run_id}/acquisitions`, `/{run_id}/events` and `/{run_id}/phases` children (all under
`/api`). The run page defaults to current non-archived home members;
`include_references=true` explicitly adds current labeled references and
`include_archived=true` includes archived members with their actual status. Child
pages require current home membership unless `as_reference=true` explicitly selects
current reference membership. Removed references and moved-away unreferenced runs
are generic 404s. A reference never borrows the home study's conditions.

Each page has `total` for the complete filtered scope, `limit` default 50/max 200,
`offset` and `selection_mode`. Optional unique `ids` (1–200) returns the complete
selected set in supplied order, requires offset zero, and refuses missing/mixed
identities with generic 404; `total` still describes the complete filtered scope.
Run labels sort by name/UUID. Acquisitions/phases sort by UUID; events by timestamp
nulls last then UUID. Filters are bounded literal run-name/acquisition-label search,
source kind only for acquisitions, and exact event/phase type for temporal records.
Every detached page includes the study record/context revisions and child pages
include the actual run data revision and home/reference identity.

Acquisition rows are recorded identities, not a claim of metric, quality, unit or
scientific eligibility. Known native-origin fields and declared instrument/channel/
technical-replicate labels are projected directly; event instants may be absent and
phase bounds may be open or event-anchored. No chart points, observations, calculated
run durations, metadata/description blobs, event resolution, file walks, evaluator
or implicit computation are used. Queries check the aggregate selected metadata size
against 256 KiB before row hydration, and complete serialization respects the same
ceiling (`413 response_input_metadata_too_large`). Existing scientific snapshot
statement/lock/transaction deadlines apply; successful and refused reads are no-store.

`GET /api/metric-types/selected` resolves 1–12 unique ordered global metric UUIDs for
an authenticated caller. It returns all selected compact labels, actual active/review
flags and catalogue epoch, or a `404 metric_not_found`. Activity/review browse filters
never erase a saved selected identity, and `is_reviewed` grants no pilot-plan approval.
The existing `/metrics/{code}` route still accepts the literal metric code `selected`.



## Descriptive prepared summaries (2026-09-05)

The viewer summary route consumes the same complete bounded prepared-study snapshot
as the matrix. It never evaluates or reads observations. Member paging happens after
all exclusions, block statistics and objective ranks. Incomplete matrix pages cannot
be passed as complete summary cohorts; over-capacity complete requests refuse.

Every selected run contributes once to a response's candidate denominator. Exclusion
precedence is reference, archived, unplanned, blank/unclassified role, non-current
freshness, then non-value scientific outcome. The response and each declared block
report these disjoint counts. Empty eligible blocks remain visible. Unexecuted units
remain a separate count. Eligible runs are current value outcomes for treatment or
control home executions. Replicate declarations are shown without implying independence.

Each declared block, with unblocked separate, reports run count, min/median/max and
arithmetic run mean, plus its treatment/control statistics. No across-block control
normalization is performed. Maximize/minimize rank current values; target ranks exact
absolute distance from the authored decimal target. Equal scores have equal dense rank;
UUID breaks display ties only. Ranking spans the complete selected eligible cohort and
keeps each run's block context. Within-range uses inclusive counts and no rank; descriptive
has no rank. These describe recorded runs, not causal effects or statistical significance.

Factor summaries require both a factor ID and an explicit planned or recorded source.
They group exact authored values by consumed immutable factor version inside each block.
Absent recorded values count as missing and never fall back to planned conditions.
The endpoint retains scope/context/catalogue/plan and execution identities, uses the
same 5 MiB payload ceiling, and keeps all response operations default-off for release.

## Prepared completion amendment (2026-09-05)

The existing `complete` transition freezes every actual home run and current authored
reference, and every active response (up to twelve), through `prepare_study`. Its version
2 response manifest retains the complete detached matrix, response labels/objectives,
active and consumed specifications, exact outcomes, freshness reasons and evidence
identities. Archived and reference context remains explicit; summary eligibility does
not alter completion coverage. Any uncomputed, unavailable, stale or non-value cell,
zero response definitions, or unexecuted planned units requires explicit acknowledgment
and an authored reason. Current complete values need no acknowledgment. Responses-disabled
completion preserves the original version 1 unavailable manifest and acknowledgment rule.

Completion locks the Experiment, Runs in UUID order, active response definitions in UUID
order, and current scalar pointers in run/response UUID order, then the active plan and
finally the catalogue epoch. Context and prepared evidence must consume the same epoch.
It never evaluates science, scans observations or writes jobs or scalar executions.
Snapshot, scalar pins, change, audit and receipt commit or roll back together.

`experiment_completion_scalar_pins` retains immutable snapshot/run/response/specification/
execution/result/input-manifest correspondence through composite foreign keys and a
complete deferred manifest check. The server-owned snapshot publication transaction
admits pins only while that snapshot is being published. Mutable result-pointer IDs are
never historical identities. Existing version 1 rows remain readable without rewriting.
Snapshots retain the 8 MiB context and 16 MiB response-manifest limits; the complete
prepared matrix also obeys its 5 MiB ceiling. Snapshot lists hydrate metadata only;
details expose the typed manifest and a bounded scalar-pin page.

## Prepared and frozen scalar exports (2026-09-05)

The existing study export supports explicit `representation=matrix` in addition to
its default design representation. Current JSON is the same selected prepared matrix;
CSV carries one shared selection/definition/specification row and deterministic
run/response cells with context, consumed evidence, outcomes, freshness and independent
job state. Complete selected-cohort identities and disjoint totals precede display
paging. The existing CSV safety and 16 MiB byte limit apply.

Completion matrix exports select only the frozen prepared manifest, including its
original labels, units, objectives, memberships and evidence identities. They never
resolve current pointers or current catalogue labels. Original version-1 unavailable
milestones retain design export and explicitly refuse numerical matrix export.

## Contained unsaved-definition preview (2026-09-05)

`POST /api/experiments/{experiment_id}/responses/preview` evaluates one explicitly
selected run against an unsaved `ScientificSpecV1` and publishes nothing. It is a
preparation, not a command: no authored receipt, no `If-Match`, no spec version, no job.

Authorisation is scientist authority, the responses capability and complete nested
visibility. Every run named by the request or by an explicit acquisition, phase or event
binding is resolved in the study and workspace before any role detail, and each bound
instance must belong to its bound run. The catalogue plan is the server's trusted active
registration; the request may not choose one.

The budget is the interactive row: ten seconds total counted from admission — covering
dispatch, the capped count, source hashing, extraction, computation and the final release
of private output — five seconds per SQL statement, a 250 ms lock wait, 1,000,000 eligible
input rows and a 5 MiB payload, with a 64 KiB request. There is exactly one ephemeral
attempt: no retry, no lease renewal and no fallback onto the 300/600-second background
job. Exceeding any limit is a structured refusal.

Both preparations run one shared streaming core. The durable path attaches its chunk
writer and retains every observation and provenance record; the preview attaches none and
keeps only the bounded source evidence the same verification produced. Selection,
eligibility, acquisition choice, window resolution, unit identity, source integrity and
all five scalar methods are that one code path, so a preview and a retained scalar computed
from the same spec and input snapshot agree by construction.

A dedicated preview thread in the worker runs beside the durable job threads and runs one
preview at a time before claiming its next; it never claims a durable job. Its watch polls
for a refusal and sets the body's stop event, and the body's guard refuses at its wall
deadline. Before anything is stored the thread has seen the body return, rereads the
recorded backend triple and proves that backend absent.

The admission slot is held until that physical proof exists, even after the logical
deadline has passed. Occupancy requires a claimed preview that recorded a scientific
backend; a request no consumer ever claimed started nothing and is
deleted with its admission, so undispatched previews cannot exhaust a principal's
preparation limit. The reaper recovers a preview whose worker died once its deadline has
passed.

Occupancy is freed as soon as exit and backend absence are proven, which is before the
caller has been handed anything, so delivery necessarily updates an already released
preview. That row admits exactly one further mutation: taking its payload. Nothing else
about it may change and a payload never returns, so a preview is delivered at most once.

Caller disconnect sets a token-fenced cancellation, which is immutable once set and
outranks every other release reason. Output is withheld unless the body has returned and
the absence of its backend is proven, and the payload is cleared on release whether or
not it is handed over, so a revoked, expired, replanned or unproven request can never
receive private scientific output.

## Active analysis refresh and history amendment (2026-09-12)

An editable analysis may request a bounded automatic refresh through a separate
scientist-authorized command when opened. Reads remain read-only. Refresh preserves
the existing command, workspace visibility, capability, idempotency and experiment
precondition rules. The server derives dependencies from the effective specification,
run revision, catalogue, plan, evaluator and resolver; it deduplicates matching work
across clients and command keys under the existing workspace admission lock.

Only newly needed pairs consume queue capacity, atomically. Existing explicit
recompute retains its original selection semantics. A matching valid result or active
job is reused; a matching failed, cancelled or expired refresh requires deliberate
resubmission rather than an automatic reopening loop. Resubmission uses current
requesting authority and never extends or transfers an existing job's credential.

New admission pins and publication checks cover both evaluator and resolver plus the
consumed data/specification/catalogue/plan. Current pointers advance only for current
dependencies, editable study state and valid existing publication fences; equal
dependency results cannot regress to an older admitted success. Use durable admission
ordering rather than assuming transaction-start timestamps describe admission order.
Failed refreshes preserve the prior successful pointer. Completed/publication pins and
all valid immutable historical executions remain unchanged.

Bounded viewer history and comparison reads use the immutable job/execution/result/
manifest correspondence with same-workspace ownership. Foreign or mixed nested IDs
return generic 404. Compare scientific evidence, including window proof, separately
from incidental execution/build identifiers. Historical formats remain readable; no
legacy admission dependency is reconstructed from today's state. Retention, capacity,
signed-expiry and live revocation checks remain in force without new delegation.

## Results matrix treatment view amendment (2026-09-18)

The prepared matrix supports factor columns, one typed column sort, treatment grouping,
and at most one numeric value predicate. These are presentation selections over the
existing detached prepared study; they do not evaluate science, scan observations,
write response results, change Summary eligibility, or manufacture executions.

Factor columns identify consumed immutable factor versions and retain stable factor
identity, name, numeric/categorical type and unit identity. A selected factor column
is one immutable version, so different versions or units are never silently combined.
Columns are derived from conditions in the complete selected original cohort, before
filtering or paging. A matrix factor-source choice is explicitly `planned` or `recorded`;
the UI initially selects planned. Missing recorded conditions remain missing and never
borrow planned values. Rows retain all authored conditions, including conditions for
hidden columns and the other source. Reference and unplanned rows retain their own
explicit state and never borrow home-study conditions.

One sort names run name, sample role, block, one selected factor-version column or one
selected response column, with ascending or descending direction. Numeric factors
compare as exact decimals; categorical factors, names, roles and blocks compare by
case-sensitive Unicode code-point order. Response sorting uses only current finite
value outcomes. Missing factors, absent roles/blocks and unusable response values sort
last in either direction. Equal present values and all missing values use ascending
run UUID as the final tie-breaker. A typed sort and the historical response-sort
selector cannot both be supplied. Historical response-sort requests retain their
existing meaning. With neither sort nor grouping, explicitly supplied run IDs retain
supplied order, otherwise UUID orders rows. Grouping without a sort uses UUID order.

The sole numeric predicate selects a displayed numeric factor-version column or a
selected response, an operator `lt`, `lte`, `eq`, `gte` or `gt`, and a finite decimal
threshold. It uses the explicitly selected factor source and that factor version's
units, or the selected response's declared output units. It performs no implicit unit
conversion. Factor comparison is exact decimal comparison; a response's finite scalar
is compared using the exact decimal spelling of its serialized value. Missing factors,
references without assignments, stale/uncomputed/unavailable response cells, and
non-value scientific outcomes do not match. References with a current numeric response
may match that response predicate; Summary's reference exclusion is not a matrix rule.

Treatment identity consists of membership, sample role, design role, block label,
nullable authored replicate-group label, and the complete set of selected-source
assignments, ordered by stable factor/version identity. Each assignment includes factor
ID, immutable factor-version ID, numeric or categorical authored value, unit ID and
dimensionless flag. All assignments participate, including hidden columns. Exact
numeric values compare as decimals without float conversion; equivalent decimal
spellings denote the same value. Absent and non-null replicate-group labels are distinct;
different non-null declarations never merge. Different blocks or roles never merge.
Replicate-kind and placement remain visible row declarations and do not imply
statistical independence. Unplanned rows, references without their own conditions,
and rows missing an assignment for any factor represented in the original cohort's
selected-source factor universe remain individual groups identified by run UUID.
An empty assignment set does not invent a treatment group.

Filtering precedes sorting. Grouping then walks the fully sorted matching rows, orders
groups by their first encountered row and retains that same ordering inside each group.
Complete groups are flattened before page slicing. A sorted grouped display therefore
means “treatment groups ordered by first matching run”; it does not claim global flat
row order or rank a group by an invented aggregate. Stable group identity derives only
from the treatment identity, never row order, page position, filter threshold or sort.
Each page supplies group total matching size, visible size, index of the first visible
member within its group, and explicit continuation-before/continuation-after flags.
Headers repeat for groups continued from another page. Pagination counts actual runs,
not headers, and never duplicates a run to fill a page.

The existing 500-home/12-reference cohort ceiling and selected-payload/complete-projection
5 MiB checks apply to the original selected cohort before predicate, sort, grouping or
page slicing. A selective predicate cannot admit an otherwise unsupported cohort.
Any sort, predicate or treatment grouping on an oversized cohort returns
`409 prepared_cohort_over_capacity`; its existing bounded UUID-page read remains
available without these operations. Original `totals`, including disjoint counts and
unexecuted units, remain unchanged by the predicate. A separate `filtered_runs` reports
the complete matching count, including zero. `resolved_run_ids` contains the complete
matching display order before page slicing for a supported cohort; on an incomplete
legacy page it continues to identify only that page and `filtered_runs` is unknown.
Selection edits reset the matrix offset to zero.

Route validation, frontend validation and request/query state, scientific `TableQuery`,
and current/frozen matrix JSON and CSV exports preserve these same typed selections,
resolved identities, original counts, filtered count and grouping context. An export
continues to describe its explicit selected page, not pretend to export every matching
row. Summary requests deliberately omit matrix factor-column/source, predicate,
grouping and sorting controls; Summary's own factor/source selectors and scientific
cohort/eligibility semantics are unchanged. The UI labels the value predicate as
applying to the table only.

Frozen completion and published artifact payloads remain immutable. Parsing and
serializing an older retained object preserves the absence of newly introduced fields
and its original bytes under the existing canonical serialization, including embedded
selection and scientific query objects. Existing historical sort fields remain readable
without rewriting them. A requested new projection of frozen evidence may derive new
selection/group metadata from that evidence alone, but never consults current labels,
conditions, pointers or catalogue data and never mutates the stored snapshot. Existing
workspace visibility, no-store, scientific read deadlines and export ceilings continue
to apply.

Explicit factor source or factor-column selection also requires the complete supported
cohort and returns `409 prepared_cohort_over_capacity` for oversized cohorts; columns
are never inferred from a legacy page. On GET routes the new `factor_version_ids`
parameter is a bounded JSON UUID array: omission means default selection and `[]`
explicitly hides factor columns. The new `sort` and `value_filter` parameters are
bounded JSON objects. Existing run/reference/response query parameters retain their
existing encoding; native scientific table queries carry arrays and objects directly.

## Complete Summary plot projection (2026-09-18)

Selecting a primary summary factor adds a complete, unpaged per-response `plot.points`
projection from the same eligible-entry loop and prepared snapshot that produces the
existing block/factor statistics and ranked member page. Each eligible run appears
exactly once, ordered by UUID, with its unchanged scalar and execution, result and
input-manifest pins. Member ranking, offset and limit never restrict or reorder plot
points. Complete top-level run context supplies the names, blocks, roles and replicate
labels; independently paged matrix or member responses must never be joined for a plot.
With no primary factor, `plot` is null and factor-free KPI behavior is unchanged.

`second_factor_id` optionally selects a distinct factor alongside the primary `factor_id`.
It requires the primary factor and uses the same explicitly selected `condition_kind`
(planned or recorded). Both factors are resolved within the visible study/workspace;
unknown or hidden factors return generic 404. Each point retains the selected conditions'
immutable version, label, exact numeric string or categorical value, unit identity and
dimensionless declaration. An absent assignment is null, including recorded assignments;
neither factor falls back to planned. A missing primary assignment remains an eligible
point and is displayed in a separate labeled missing-value strip, never at numeric zero.

The plot uses numeric positions for numeric factors and columns for categorical factors,
with incompatible immutable primary versions separated. Declared blocks, including
unblocked, remain separate facets while second-factor colour shows interaction levels
simultaneously. One dot represents one eligible run; deterministic horizontal pixel offsets
may separate coincident dots but never modify their values. Existing block/factor group
statistics supply exact level means; these means include all secondary-factor levels and
are labeled accordingly, not presented as per-colour means. No normalization, fit,
causal effect, significance or replicate-independence claim is introduced.

For within-range objectives the authored low/high bounds supply visible horizontal limits,
with the existing inclusive membership counts; no inferred range replaces them. Other
objectives retain their existing semantics. Statistics and member tables remain available.
The complete-cohort and 5 MiB prepared/summary ceilings still apply to the enlarged payload;
excess refuses the whole request without point truncation or decimation. This projection
adds no observation read, method, retained store, artifact kind or query kind. Historical
summary fields absent from retained data remain absent on serialization; existing artifact
payloads and completion snapshots are not rewritten.

## Summary member ties (2026-10-15)

Each summary member carries `tied`, true when another eligible member of the complete
ranked cohort has the same dense rank and false for unranked objectives. It is computed
before member paging, so a tie that straddles a page boundary is reported on both pages;
viewers read the field rather than comparing ranks within a page.

## Ungated curation commands (2026-10-23)

The command executor also runs five curation commands without a capability, because no
capability gates curation: `curation.mark_invalid`, `curation.mark_suspect`,
`curation.restore_quality`, `curation.deviation_note` and `curation.edit_value`. Every
other gate still applies to them: the advisory lock, live workspace authority, receipt
replay, the command deadline and the final credential check; visibility comes from the
workspace-scoped lookups inside each handler. The five are named in
`UNGATED_OPERATIONS` (`app/services/command_receipts.py`) beside the run and sample
commands and `response_job.cancel`; every operation outside that set still requires a
capability.

## Preview admission lock wait (2026-10-27)

This changes one figure of the interactive budget of the contained unsaved-definition
preview. Its admission transaction waits at most 2,000 ms for a lock, under a 5,000 ms
transaction total, instead of 250 ms: it serializes on the workspace control row, which a
recompute enqueue holds inside its own command, and a 250 ms wait would refuse previews
whenever one is in flight. A wait that runs out answers `503 {"code": "preview_busy"}`
with `Retry-After: 1` and writes nothing. The ten-second total still counts from
admission; release and cancellation keep the 250 ms lock wait.

## Plan approvals name an absent-unit rule (2026-10-28)

This amends the trusted pilot plan. `PilotCataloguePlan` is schema version 2. Every
approval names the metric's `canonical_unit_id` and an `absent_unit` rule, `withhold` or
`adopt_canonical`, and its rationale records why the rule holds. An approval carrying
`dimensionless` is refused with `dimensionless_approval_removed`, naming the approval and
the value; the operator command reports it as an issue and writes nothing. No approval
covers a dimensionless output or rate basis, so such a definition refuses with
`output_conversion_not_approved` or `rate_input_basis_not_approved`.

A registration stored under schema version 1 stays immutable and audited, but reads as
inactive: admission refuses with `pilot_plan_inactive`, preparation reports no active
plan and rate activation refuses until a schema-2 plan is registered and activated.
Retained manifests record the consumed approval in plan identity schema version 2;
manifests retained under version 1, with `dimensionless`, stay readable in history and
diffs. A changed `absent_unit` changes the plan digest, so retained results report
`plan_changed` until recomputed.

## No per-observation unitless review (2026-10-28)

The trusted pilot plan is the only place a missing unit is accepted: an approval's
`absent_unit: adopt_canonical` admits rows whose source gave no unit, behind the mapping
gate. The workspace-admin review that confirmed such rows one batch at a time is
removed, and review evidence it wrote earlier no longer admits a row to a response job;
those rows return after their source is reprocessed under an adopting approval or with a
unit declared on the column mapping.

## A worker restart and the reaper

An attempt is owned by the worker process whose job thread claimed it; nothing it runs
outlives that process. When the worker exits, by a stop, exit code 70 or a kill, its
attempts stop renewing their lease. The reaper of the next worker finalises each one once
its lease or deadline has lapsed, after the registered scientific backend is confirmed
absent by PID, start time and application name. A lapsed lease is recorded as
`lease_expired` and retries; the recorded host and PID namespace are not consulted.

Two owners never publish the same attempt. Publication runs in one transaction that locks
the job and the attempt row, checks the token, the cancel marker and that the attempt is
unfinished, and reads the lease and deadline against the database clock at the final
fence. The reaper's finalisation locks the same rows in the same order and sets the
attempt finished. Whichever commits first wins: an owner that finds the attempt finished
or lapsed publishes nothing, and a published attempt keeps `published`.

## Missed heartbeat (2026-11-07)

This amends contained execution. The heartbeat locks the attempt row under the 2,000 ms
control lock timeout, and a job's publication holds that row from its fence to commit,
for up to its 60 s budget. A heartbeat that cannot take the row within its lock timeout
is a missed beat: the job's watch logs it and beats again one interval later, as it does
for any other database error in the heartbeat.

A missed beat never renews the lease, so the lease still lapses when a worker stops
renewing it, and the publication fence, the heartbeat and the reaper all compare it with
the database clock. With the default 120 s lease and 20 s heartbeat, each missed beat
costs about 22 s, so four consecutive missed beats leave the lease live and the fifth
beat, about 108 s after the last renewal, must renew it. A publication that holds the row
for its whole 60 s budget misses at most three beats.

## The reaper leaves its own job threads' attempts

While one of the worker's job threads runs an attempt, the worker's reaper never
finalises it, whatever selected the attempt: an expired lease, a deadline, a cancellation
or an unreleased finish. That thread stops its own body and records the outcome. The
reaper still cancels and terminates a backend past its SQL deadline.

A body stopped by its worker reports `worker_stopped`, not `cancelled`. A
cancellation is recorded on the job and attempt, and a job with a cancellation request
becomes `cancelled` whatever code its attempt reports, so the signal alone never means a
user cancelled. `worker_stopped` retries like `supervisor_lost` and `lease_expired`, within
the same three attempts.

## Lapse order and slot occupancy (2026-11-07)

This amends contained execution. When an attempt's lease and its wall deadline have both
run out, the one that ran out first names the failure: `lease_expired`, which retries, or
`deadline_exceeded`, which is terminal. A lease and deadline that run out at the same
instant are `deadline_exceeded`. The heartbeat, the publication fence, the job threads and
the reaper, for response attempts and artifact materialization attempts alike, read
both bounds against the database clock and name the lapse through one function
(`app/services/attempt_state.py`). A preview has no lease, so its only lapse is
`preview_deadline_exceeded`.

One predicate in the same module decides whether an attempt holds a slot. A response
attempt holds one of its workspace's execution slots from its claim until its release. A
preview or materialization attempt holds its preparation slot through its admission, and
past the admission's expiry only while it recorded a backend. The admission expires at
the attempt's wall deadline and an unfinished admission is counted for 5 s more, because
a body still running then ends its worker; after those 5 s only a registered backend can
still be working. Expiry deletes an unoccupied
preview row a minute after the admission expires. Admission counts and preparation expiry
use this predicate. The reaper recovers every claimed attempt not yet released, the
condition the predicate is built on, so every attempt admission counts as held is one the
reaper recovers.

## Deferred work lives with its session (2026-11-07)

This amends the signed-expiry recheck. Deferred work started from a browser session
stores the session family's id in its credential snapshot. Before publication, a session
credential is current while that family is live: not revoked and inside its refresh
window, read on the database clock through the one session-liveness predicate. The access token's own expiry no longer gates publication. A
job queued a minute before its access token expires publishes once the browser has
refreshed, and a sign-out, password change, reuse detection or deactivation before
publication refuses it as revoked authority: `authority_revoked` for response jobs,
`authorization_revoked` for artifact requests. An API key is
still matched against its live hash, and a delegated credential is still checked against
its own expiry.

A command that commits in the transaction that admitted it decides session liveness once,
at admission. The session row stays share-locked until commit, and liveness reads the
transaction's start time, so the session can stop being live before commit only through
the command's own writes. Those commit: an administrator who sets their own password
revokes their own session in the same change. Deferred work publishes in a later
transaction, so it rechecks the session family, under the same share lock, before it
publishes.

## Host proof of a dead PID namespace or earlier boot (2026-11-07)

This amends contained execution. Attempts claimed in a PID
namespace that no longer exists, or in an earlier boot of the same host, are released on
evidence read from the host, the only place that sees every process and keeps the boot
history. A PID namespace exists while a process lives in it or a reference such as an
`nsfs` bind mount holds it, and no process can enter it once its init has exited. No
process survives a reboot.

`make release-stranded-attempts` runs as root in the host's initial PID namespace and
refuses anywhere else. It takes exactly one of two targets.

- `--pid-namespace-inode N` is exit evidence for namespace `N` on the current boot when no
  host process's `/proc/<pid>/ns/pid` names `N`, no `/proc/<pid>/mountinfo` has an `nsfs`
  mount of `pid:[N]`, and every process could be read. Any reference, or any process it
  cannot read, refuses with the inode and the reason. An inode names a namespace only
  within one boot, so this target never touches an attempt from another boot.
- `--host-boot-id B` is exit evidence for boot `B` when `B` is not the current boot and
  the host's journal (`journalctl --list-boots`) lists it as an earlier boot of this host.
  It refuses with the boot id and the reason when `B` is the current boot, the journal
  cannot be read, the journal keeps no earlier boots, or the journal does not list `B`.
  A boot id the journal does not know may be another host's, so a different boot id on
  its own is still not evidence.

With that evidence the recorded children and supervisors have exited, so each unreleased
response, preview and artifact attempt recorded under the target is finalised as
`supervisor_lost` through the finalisers the watchdog uses, with exit confirmed. Release
still requires the registered backend confirmed absent: the database outlives a reboot of
the runtime host unless it ran there too, and an unconfirmed backend keeps the attempt
occupied until a rerun confirms it. An attempt that had already finished keeps its own
terminal reason. A rerun with nothing left releases nothing. `stuck_states` prints the
command for each other PID namespace on the live boot and for each other boot.

## A session family has an absolute lifetime (2026-11-07)

Decided for #1816. This amends "Deferred work lives with its session". A session family is
live while it is not revoked, is inside its refresh window, and started less than the
session lifetime ago: `JWT_SESSION_TTL_SECONDS`, default 30 days, counted from
`user_sessions.created_at` on the database clock. Rotation does not extend it. The one
session-liveness predicate carries the bound, so refresh, reads, command admission and
deferred publication all refuse a family past it, however recently it rotated, with the
refusals they give a family past its refresh window: `401 invalid_refresh_token` on
refresh, the `401` of an expired access token on a read, `401 credential_revoked` on a
command, and revoked authority on deferred work. The family is not marked revoked; the
purge deletes it as it deletes any family that is no longer live.

A session lifetime shorter than the refresh lifetime is accepted and ends every session at
that age; each bound applies on its own, and the shorter one decides.

## An unproven retry stays running and is reported (2026-11-07)

This amends contained execution. A retryable failure whose backend absence cannot be
proven leaves the attempt finished and unreleased, and its job `running` with its slot
occupied: requeueing it would let a replacement run beside a science backend that may
still be working. It gets no deadline that fails the job. The reaper retries the proof on
every pass and requeues the job once release commits. Once the attempt's lease or
deadline ended more than one reaper pass ago,
`python -m app.db.stuck_states` lists it as a `contained_attempt` row with `stuck`
`past_deadline`.

## Session time on the database clock (2026-11-07)

Decided for #1837. This amends "Deferred work lives with its session" and "A session
family has an absolute lifetime". Every session time is stamped and decided on the
database clock at the statement that reads it, `statement_timestamp()`, never the
application host's clock and never the transaction's start time: `created_at`,
`last_rotated_at` and `revoked_at` are written from it, and the refresh window, the
session lifetime, the rotation grace and the demo session cap are measured against it.
A liveness check made late in a transaction, such as deferred work's recheck before it
publishes, or command admission after the command's advisory lock wait, refuses a family
that lapsed after the transaction began.

A command still decides session liveness once, at admission, under the share lock held
until commit. A family that reaches the end of its refresh window or lifetime after
admission does not undo the command, as the command's own revocation of its session does
not.

Revoking every family an account holds changes only families still live. A family
revoked earlier keeps its first `revoked_at` and `revoked_reason`, including one whose
revocation commits while the bulk revocation waits for its row: a sign-out followed by a
deactivation stays `logout`.

## Cancelling an unclaimed preview frees its slot (2026-11-07)

`cancel_preview` (`app/services/response_preview.py`) finishes the preparation admission
of a preview no consumer has claimed, in the transaction that records the cancel, so a
caller who disconnects or whose wait ends gets the slot back at once instead of at the
admission's expiry. A claimed preview keeps its admission until the preview thread has
seen its body return and its backend absent. The cancel's `UPDATE` and the consumer's `FOR UPDATE SKIP
LOCKED` claim take the same row lock: a consumer skips a preview whose cancel is in
flight, and a cancel that waits on a claim sees it committed and leaves the admission
to the consumer.

## Declared job moves and closed failure codes (2026-11-07)

This amends "Jobs, attempts and cancellation". `RESPONSE_JOB` in
`core/response_job_status.py` declares the six moves a response job makes: a claim makes
`queued` to `running`, a cancellation command makes `queued` to `cancelled`, publication
makes `running` to `succeeded`, and finalising an attempt makes `running` to `queued`,
`failed` or `cancelled`. A terminal job never changes. A queued job never fails; it is
cancelled or claimed. The job guard trigger allows exactly these pairs, and an ORM write
of any other pair fails before flush.

The failure code is closed: `ResponseFailureCode` lists every code, and a CHECK on
`response_jobs.failure_code` refuses any other. An attempt's `terminal_reason` is
`published` or one of those codes, and a CHECK on `response_job_attempts` refuses any
other. The API returns `failure_code` as that closed set. `docs/ops/response-runtime.md`
gives each code's meaning and whether it retries. A job body that reports a code
outside the set is recorded as `internal_error`, and finalising an attempt with one is
refused before anything is written.

## Recompute skips a pair with a live job (2026-11-07)

Decided for #1858. This amends "Recompute admission" and the refresh amendment's
"Existing explicit recompute retains its original selection semantics". Recompute applies
refresh's live-job rule: under the workspace control lock, a selected pair whose matching
dependency job is `queued` or `running` is not queued again, whatever the command key. A
pair whose matching job is terminal, or that has none, is queued, so recompute still
replaces succeeded, failed and cancelled work. Only queued pairs count against queue
capacity. The 202 receipt is unchanged and does not list skipped pairs, as refresh's does
not; the batch it names records how many jobs it queued, `0` when every selected pair is
live.

## Preparation admissions on the database clock (2026-11-07)

Decided for #1868 under ADR-0010 rule 6. `admit_preparation` reads the database clock
after the principal's advisory lock and the workspace control row lock. The minute's
rate, the live count and the new admission's `admitted_at` and `expires_at` all use that
instant, and a preview takes its `deadline_at` and `created_at` from its admission. The
expiry sweep deletes an admission whose `expires_at` is more than a minute behind
`statement_timestamp()`. An early release writes `finished_at` from the database clock
too, because the table requires `finished_at >= admitted_at`.

## Attempt claims on the database clock (2026-11-07)

Decided for #1888 under ADR-0010 rule 6. A response job claim reads the database clock
once, after the workspace control row lock and the job row lock. A materialization
claim takes the `admitted_at` of the admission it creates, which is read after the
request row lock, the principal's advisory lock and the workspace control row lock. The
attempt's `claimed_at` and `heartbeat_at` are that instant, and its `sql_deadline_at`,
`wall_deadline_at` and `lease_expires_at` are measured from it. Heartbeats already renew
the lease from `clock_timestamp()`.

## The admission sweep keeps an admission a preview row names (2026-11-07)

Decided for #1888. The expiry sweep deletes the expired previews that hold no slot, then
the expired admissions that no preview row and no materialization attempt names. A
preview released between the two statements keeps its row and its admission until the
next sweep, instead of failing the admission delete on its foreign key.

## A job's memory is the worker's

Response jobs, materializations and previews run in the worker process, so the worker
container's memory limit bounds them together with ingestion. A job that exhausts it ends
the worker, and its attempt is recovered like any other attempt of a lost worker.

## Only a claim changes the attempt count (2026-11-07)

Decided for #1869. This amends "Declared job moves and closed failure codes". The claim,
`queued` to `running`, raises a job's attempt count by exactly one, and the job guard
trigger refuses any other update that changes it, so a requeue, cancellation or failure
keeps the count the claim set.

## Remaining wall time on the database clock (2026-11-08)

Decided for #1893. This completes "Attempt claims on the database clock" for the timers
that enforce those deadlines. The response, materialization and preview job threads read
the database clock once, right after the claim, and turn the claim's `wall_deadline_at`
(a preview's `deadline_at`) into a `monotonic()` instant. The job body receives that
instant (`wall_deadline_monotonic`, or `deadline_monotonic` for a preview) and its guard
refuses from it; the watch's 5 s backstop counts from it too. No host wall clock enters
either. A host whose clock runs ahead of the database no longer refuses a fresh attempt at
once, and one running behind no longer lets a body outlive the database's deadline.

## Job and attempt finish times on the database clock (2026-11-08)

Decided for #1894 under ADR-0010. This amends "Declared job moves and closed
failure codes" and "Jobs, attempts and cancellation". Every writer of a declared job move
other than the claim writes the columns `RESPONSE_JOB` lists for it, on the row it
already holds locked: the control revision advances by one, a finish writes `finished_at`
from `statement_timestamp()`, and a cancellation writes `cancel_requested_at` the same way
unless it is already set. A cancellation of a running job writes its `cancel_requested_at`
from the same clock, and the attempt it names takes the job's value. Finalising an attempt
reads the database clock after the job and attempt row locks and stamps the attempt's
`finished_at`, `exit_confirmed_at` and `released_at` from it; publication reads it after
the publication fence and stamps the attempt's `finished_at` and the pointer's
`published_at` from it. The application host's clock decides none of these times.

## Materialization and preview stamps on the database clock (2026-11-08)

Decided for #1907 under ADR-0010. This extends "Job and attempt finish times on the
database clock" to materialization requests and previews. Finalising a materialization
attempt reads the database clock after the request and attempt row locks and stamps the
attempt's `finished_at`, `exit_confirmed_at` and `released_at` and the request's
`finished_at` from it; publication stamps the request's `finished_at` from the database
clock after its fences. A materialization cancel reads the database clock after locking
the request and its unreleased attempt and stamps `cancel_requested_at` (and a queued
request's `finished_at`) from it. A preview's `claimed_at`, its finish stamps and its
`cancel_requested_at` come from the database clock, read after the preview row lock.

## The preview route waits on the database deadline (2026-11-08)

Decided for #1916 under ADR-0010. This extends "Remaining wall time on the database
clock" to the preview route. Inside the admission transaction, after the admission's
locks, the route reads the database clock once and turns the preview's `deadline_at` into
a `monotonic()` stop time. Its wait for the consumer gives up with
`preview_runtime_unavailable` at that stop time, and the release's transaction budget is
the time left until it. A host whose clock runs ahead of the database no longer cancels a
live preview or refuses a prepared one, and one running behind no longer waits past the
database's deadline when no runtime claims the preview.

## A queued row carries no cancel marker (2026-11-08)

Decided for #1924 under ADR-0010. This amends "Declared job moves and closed failure
codes" and extends it to materialization requests. A `queued` response job or
materialization request never has `cancel_requested_at` set: a CHECK on each table,
`chk_response_jobs_queued_uncancelled` and `chk_artifact_requests_queued_uncancelled`
(revision `queued_cancel_20261108_01`), refuses one. No claim and no `make stuck-states`
finder selects such a row, so it would wait forever. Cancelling a queued row finishes it
as `cancelled` in the same command, and finalising an unpublished attempt of a row
whose cancellation was requested ends the row as `cancelled`, never `queued`, even when
the attempt's failure would retry. The revision adds each CHECK over the stored rows, so
a stored row that breaks it stops the upgrade.

## A worker stop ends the running attempt

SIGTERM or SIGINT to the worker sets its stopping event. Each response and
materialization job thread's watch then sets its body's stop event, the body's guard
refuses with `worker_stopped` at its next checkpoint, and the thread terminates the
registered backend by identity and finalises the attempt as `worker_stopped`. Release
still follows backend absence, so an unconfirmed backend leaves the attempt unreleased for
the reaper. A released `worker_stopped` attempt requeues its job within the same three
attempts; a job with a cancellation request still becomes `cancelled`, and an attempt
that had already published keeps `published`. A running preview is left to finish within
its ten seconds.

The worker's compose `stop_grace_period`, 75 s, outlasts a publication's 60 s lock bound
and the finalisation after it, so a redeploy finalises a running attempt as
`worker_stopped` instead of leaving it for the reaper to record as `lease_expired`.
