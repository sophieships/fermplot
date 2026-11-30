# Measurement Read/Write Contract

**Status:** Locked on 2026-03-22  
**Backlog references:** `#197`, `#171`, `#172`, `#173`, `#174`, `#175`, `#184`, `#188`

## Summary

The repo already has a staged flow of raw → normalized → curated measurements. This contract defines which layer is authoritative for each use case, how quality state is stored, and where data corrections execute.

## Decisions

### Canonical read surfaces

- **Run detail:** read channel rows with point overrides applied
- **Comparison and bulk data:** read channel rows with point overrides applied
- **Export:** read channel rows with point overrides applied for user-facing values (`run-data.md`, "Acquisition series and prepared bundles amendment")
- **Quality review:** read channel rows with point overrides applied ("Quality review listing amendment")

Channel rows with point overrides applied are the public source of truth.

### Canonical mutation surface

- All actual user-facing data corrections execute through one correction service. It addresses a point by its source cell and writes point overrides ("Point overrides").
- `CurationAction` records intent, history, and audit context around the executed correction.
- There must not be a second mutation path for change control or curation-specific edits.

### Action semantics

- `mark_invalid`
  - writes a point override
  - records a `CurationAction`
- `remap_metric`
  - updates `MetricMapping`
  - reprocesses affected curated rows through the same correction/reprocessing path
  - records a `CurationAction`
- `add_deviation_note`
  - is ledger-only
  - does not mutate measurement values

### Reversal semantics

- Reversal happens at the correction-service layer, not just by toggling a curation row.
- A reversal must restore the prior state of each point and record the corresponding audit entries.

### Quality vocabulary

- The only quality enum values are `good`, `suspect`, and `bad`.
- Interpolation is represented as a validation flag, not a quality enum.
- The ingestion pipeline and database constraints must be updated to remove `questionable`.

### Shared flag shape

- Persist `validation_flags` as structured objects with this shape:
  - `{rule, severity, message, params}`
- `severity` is one of `info`, `warn`, or `error`.
- Rules may append multiple flags to a measurement.
- A rule and the duplicate-time check read the points of one group (one acquisition,
  metric, unit and native time frame) as arrays in time order: time in hours and value
  in the canonical unit, NaN where the source gave no usable number. They name a flagged
  point by its position in those arrays, not by source row index, because two columns
  of one metric put two points of a group on one source row. They never read a stored
  row; the ingestion pipeline builds the arrays and applies the result.

### Flag propagation

- `MeasurementNormalized` is the authoritative storage location for rule output.
- Curated read surfaces must expose relevant quality state without inventing a second flag model.
- The default v1 behavior is:
  - keep normalized flags on `MeasurementNormalized`
  - propagate summary quality to curated rows as part of the normalize-to-curate step
  - expose detailed validation flags through quality-focused APIs or joined read services when needed

### Comparison and bulk-data behavior

- Comparison endpoints should read curated data, not normalized rows directly.
- Any normalized-data joins used internally for diagnostics must stay behind a service boundary and not redefine the public comparison contract.

## Required downstream behavior

### `#171`

- Extend the validation pipeline beyond min/max checks.
- Output structured `validation_flags` with the shared shape in this contract.

### `#172`

- Standardize existing `quality` and `validation_flags` fields instead of adding `quality_status` and `quality_reasons`.
- Expose quality state in retrieval APIs consistently with the curated-read contract.

### `#173`

- Model `CurationAction` as the ledger around the correction service.
- Store enough context to audit and reverse executable actions.

### `#174`

- Implement curation endpoints only.
- Do not define `GET /api/audit-logs`; that belongs to `#139`.

### `#175`

- Build bulk comparison reads on curated data.
- If normalized data is needed for diagnostics, keep that behind an internal service boundary.

### `#188`

- Change control should wrap curated corrections and metric edits in approval workflow.
- It must reuse the correction service and the metric revision mechanism instead of creating parallel systems.

## Non-goals

- No second public read model for comparison based on normalized rows
- No duplicate quality storage system
- No standalone measurement-edit endpoint that bypasses the correction service

## Value-fidelity oracle amendment (2026-09-02)

[`fixtures/value-fidelity/`](fixtures/value-fidelity/) is the canonical
value-fidelity oracle for the raw, normalized, and curated measurement layers and
their public run-data and comparison reads. Regeneration must run the committed
script through the real upload and ingestion pipeline against an explicitly
selected test database. A change to `expected.json` is permitted only when the
commit message cites the dated contract amendment that requires the new values.

## Correction identity and replay-on-reprocess amendment (2026-09-02)

Decided 2026-09-02 for issue #685. This section states the target behaviour. The
schema revision, the replay step, and the fault-injection barrier that enforce it
land in later commits; until they do, a reprocess still discards corrections and
this section is the spec those commits must satisfy.

### Stable correction identity

- A point is addressed by its source cell, `(data_source_id, column_name, row_index)`.
  The curation requests take it as `points` (or `point` for a value edit, with the
  point's metric and unit, "Value edit guard"), and the quality review listing returns
  it on every point. A cell that names no stored point
  of the caller's workspace is a `404`.
- Every `CurationAction` on points records the cell of each as `target_identity`,
  `{"kind": "measurement", "primary": {data_source_id, row_index, column_name}}`.
  The cell is unique within one generation of a data source and names no generation.
- `time_hours` is never part of the identity, because the strict-origin work
  rebases it and an identity keyed on it would break on the next backfill.
- `before_state` and `after_state` hold, for each point, its cell, quality, numeric
  value and metric. `affected_count` is the number of points. The action response
  holds no row ids.

### Replay on reprocess

- A reprocess replays every non-reversed action for the data source onto the new
  generation inside the same scientific transaction, after the canonical
  generation is replaced and before the job is completed. Points are resolved
  through `target_identity`. A replayed action writes its point overrides again
  from its after-state.
- A correction that waited behind a reprocess of the same data source applies to
  the new generation when the cell is still there. A value edit also needs the cell's
  metric and unit to be the ones it names ("Value edit guard").
- An action that sets a value (`edit_value`, or the `reverse_action` of one) is replayed
  only when the column of each target cell is on the metric and unit its after-state
  names. Otherwise it is an orphan with `channel_changed`. A quality mark, a restore and
  their reversals replay whatever the column's metric or unit.
- Replay records each action's outcome on the source ("Replay outcomes"). Each
  replayed action also appends one `curation_replayed` audit event. The audit key
  is `<job>:<attempt>:<event>:<action>`, so replaying an action again within one
  attempt leaves one event. The event is required: when its insert fails, the
  replay fails with the database error, whatever `AUDIT_STRICT` is.
- `remap_metric` triggers this replay like any other reprocess and reports the
  replay summary in its result.
- Reversal of a replayed action resolves the current points through
  `target_identity`, so the ledger reverses cleanly across generations.

### Orphans

- An action whose target no longer exists in the new generation (the column or
  row is gone from the re-uploaded file) is an orphan on that data source. Its
  outcome on the source is `orphaned` ("Replay outcomes"). It is also audited with a
  `curation_orphaned` event naming the action id, and the job result carries a coded
  warning listing the orphaned action ids.
- An orphan is never silently skipped, and a reprocess is never refused because
  corrections exist. Refusing reprocess while corrections exist (a `409`) is an
  acceptable interim guard only if replay cannot land before the stable-samples
  work, and it must not be the end state.

### Replay outcomes

`curation_replay_outcomes` holds one row for each curation action and each data source
it targets that was reprocessed while the action was applied: the ingestion job of the
latest such reprocess, `outcome` (`replayed` or `orphaned`) and `orphan_reason`. `orphan_reason` is NULL
exactly when the action replayed, and otherwise one of the reasons in "Rejected target
identity amendment". Replay writes the row in the transaction that writes the action's
overrides, and a later reprocess of the source replaces it. A source not reprocessed
since the action has no row. A reprocess does not replay a reversed action, so a reversed
action keeps the rows it had when it was reversed.

Curation history and reversal read these rows. See the writer inventory's
[Audit trail](workspace-writer-inventory.md#audit-trail) for audit access.

The row's `workspace_id` is part of its reference to the action and to the data source,
and its job is one of the source's jobs, so all four are in one workspace. Deleting the
action, the source or the job deletes the row.

### Crash boundary

- Replay is inside the science transaction, so a crash after replay and before
  commit leaves the prior generation and its corrections canonical, and a retry
  converges to the replayed state with one revision increment. The
  fault-injection suite gains a barrier at that point when replay lands, and the
  ingestion-worker contract's barrier count is amended in the same change.

## Empty reprocess amendment (2026-09-04)

"Replay on reprocess" says a reprocess replays every non-reversed action onto the
new generation after the canonical generation is replaced. That holds for every
reprocess that replaces a generation, and only those: a reprocess whose staged
generation curates no rows replaces nothing, so it replays nothing. It aborts
before the replay lock as a coded permanent input error and the whole attempt
rolls back, leaving the prior generation, its actions and their resolved targets
untouched — the actions are neither replayed nor orphaned. See "Empty
generation" in `docs/contracts/ingestion-worker.md` for
the codes and the rolled-back state (#706).


## Synchronous remap failure and request replay amendment (2026-09-05)

Metric remaps and their reversals remain synchronous. A reported execution failure
terminally closes the job: neither the queue worker nor operator retry may apply it
later, including when the cause was transient. The scientific savepoint rolls back
before the failed action is committed. A database error outside the handler's
scientific savepoint rolls back the outer attempt savepoint and records a terminal
job failure and audit event instead of leaving a poisoned session or a pending job.

The three remap/reversal HTTP endpoints accept an `Idempotency-Key` UUID header.
Clients retain the same key when retrying one intent, and use a new key for a new
intent. Keys are scoped to the authenticated principal and selected workspace.
A repeated key with the same route target and body returns the recorded outcome,
including the original action identity and run revisions, without executing work or
advancing revisions. Reusing it for different input returns 409. Concurrent copies
serialize before execution, and successful and failed outcomes survive a restart in
the existing append-only audit ledger. A request without a key is a new intent.


## Rejected target identity amendment (2026-09-20)

A stored `target_identity` field that does not hold the value its shape requires —
`primary.data_source_id` that is not a UUID, `primary.row_index` that is not an
integer or `primary.column_name` that is not a string — is rejected with the field
and the value named, not resolved to "no target found".

Resolving current targets for a reversal raises a curation validation error whose
message names the field and the value, so the caller sees a `422` naming what was
rejected instead of a `404` that reads as a deleted row. Replay cannot fail a
reprocess over one bad ledger row, so it records the action as an orphan as
before, and the `curation_orphaned` audit event's `after` payload gains
`rejected_identity`: the same message, or null when the orphan is an ordinary
missing target.

Every orphan records `orphan_reason`, on its outcome row ("Replay outcomes") and in its
`curation_orphaned` event, so an orphan never reads as a vanished cell when it is not one:

| `orphan_reason` | The action is an orphan because |
| --- | --- |
| `target_missing` | a target column or row holds no point in the new generation |
| `identity_rejected` | a stored target identity is rejected; `rejected_identity` holds the message |
| `after_state_names_no_cell` | the action was recorded when a snapshot named a measurement row id, so its after-state cannot be laid on a source cell |
| `after_state_incomplete` | the after-state holds no snapshot, or no quality, for a target cell |
| `channel_changed` | the action sets a value, and the column of a target cell is now on another metric or unit than the after-state names |

An action with `after_state_names_no_cell` holds no override after the reprocess, so its
points read as the generation stored them until a person applies the correction again.
Its reversal still pairs each target identity with its before-state by position.
Replay records the orphan and does not refuse: one unreadable ledger row must not fail
every later reprocess of its source.

<a name="samples-and-assay-results"></a>

## Sample and assay immutability amendment (2026-10-14)

Decided 2026-10-14 for issue #383. No user command edits or deletes an individual
`Sample` or `AssayResult` row after it is written. The write API and ingestion create
them, and the curation path (`CurationAction`, `CorrectionService`) covers curated
measurements only. Three system behaviours that change these rows stay as
"Assay generations" and "Replay and visibility" in
`docs/contracts/ingestion-worker.md` define them. Ingestion fills absent sample
metadata and attempts an audit entry. If the insert fails and `AUDIT_STRICT` is
false, the update can still commit. Ingestion rejects conflicting values. Generation
reset and canonical replacement delete generation-owned assay results and import
associations, never physical samples. The run-origin projection recomputes the derived
`sample_time_hours` from `sample_ts_utc` when a run's origin changes.

Reopen this decision when a user needs to correct an entered assay value. The
correction then goes through the curation journal with before/after snapshots and
reversal, which needs a new target type and taxonomy on `CurationAction` and an
appended migration extending its `action_type` check.

## Quality review listing amendment (2026-10-17)

Decided 2026-10-17 for issue #1286, restated 2026-11-16 for #2205. The quality review
listing, `GET /api/data/normalized`, returns the run's stored points: one entry for each
point of each channel row, with its source cell. `value_numeric`, `quality` and
`validation_flags` are what ingestion stored. `curated_value_numeric` and
`curated_quality` are the same point with its overrides applied, and the `quality` filter
applies to `curated_quality`, as run data's quality set does. A curation target picker labels each point with its curated value and
quality. A column that has no channel row, such as one whose unit did not resolve, has no
entry. An unavailable point has a null `value_numeric` and `curated_value_numeric`.

## Queued remap and reversal amendment (2026-10-27)

Decided 2026-10-27 for issue #1340. This replaces "Metric remaps and their reversals
remain synchronous" and the audit-ledger request replay of the "Synchronous remap
failure and request replay amendment (2026-09-05)", and reverses the synchronous remap
decision (F-18) of #886.

A metric remap, by mapping or by data-source column, and the reversal of a
`remap_metric` action are admitted on the scoped command runner and answer `202` with a
command receipt whose result is `{"kind": "ingestion_job", "id"}` and whose `Location`
is `/api/ingestions/{job_id}`. Admission refuses what the job would fail on (unit
selector, active metric, unit, confirmed mapping; for a reversal, an applied remap with
a recorded before-mapping and source) and a source that already has an active
generation (`409 ingestion_already_active`), then queues one job and its audit row. It
changes no mapping, measurement, action or revision.

`Idempotency-Key` is required and the receipt is the replay record: a repeat with the
same key and body answers the same receipt with `Command-Replayed: true` whatever the
job's state, and queues nothing; the same key with a different body is
`409 idempotency_key_mismatch`. Outcomes recorded under the earlier audit-ledger keys
are no longer read.

The job runs once. On success the mapping change, the reprocess generation with
correction replay, the curation action and exactly one run revision increment commit
together. Any failure is terminal and is never applied later, whether by the worker or
by operator retry. A failure inside the handler's scientific savepoint keeps the failed
action; a database error outside it records only the terminal job failure. Neither
moves a revision. `GET /api/ingestions/{job_id}` is the status resource: it reports the
job's status, `error_code`, `safe_error_message`, `curation_action_id` and, on success,
`result.data_revision`. The 15 s command budget covers admission only; the ingestion
lease bounds the job.

Reversing any other action stays synchronous on the runner and answers `200` with the
action, so the reverse route has two success shapes, predictable from `action_type`.

## Value-kind preservation amendment (2026-10-28)

Decided 2026-10-28 for #1660. A value edit, `POST /api/curation/measurements/edit-value`,
takes one finite `value_numeric`, and a stored point is numeric. An edit of an unavailable
point is refused before mutation with `422 {"detail": {"code": "value_kind_change"}}`.
An edit of an available point uses the existing correction journal and reversal path.

## Value edit guard (2026-11-18)

Decided 2026-11-18 for #2205. A source cell names no metric and no unit, and a remap
gives the cell's column another metric or unit without changing the cell. So a value edit
also sends `measurement_type_id` and `unit`, exactly as the quality review listing gave
them for the point (`unit` may be null). The edit reads the point after it holds the data
source. If the point's metric or unit is not the one sent, the edit is refused before
mutation with

`409 {"detail": {"code": "point_channel_changed", "message": ..., "measurement_type_id": ..., "unit": ...}}`

where `measurement_type_id` and `unit` are the point's current ones. It records no action
and writes no override. This covers an edit sent from a listing read before a remap, and
an edit that waited behind the remap's reprocess. The status is `409` because the request
is well formed and the stored state it was made against has changed, as for the other
changed-state refusals; `412` is kept for an `If-Match` precondition.

Replay and reversal compare in the same way. Each snapshot an action records holds the
point's `measurement_type_id` and `unit`, so a value replayed or restored is compared with
the metric and unit it was recorded on:

- Replay orphans an action that sets a value when a target's column is now on another
  metric or unit (`channel_changed`, "Rejected target identity amendment").
- A reversal that restores a value refuses with the same `409 point_channel_changed` when
  a target is now on another metric or unit. A target on a source that orphaned the action
  is skipped instead ("Orphaned action state amendment").

A snapshot recorded before snapshots held `unit` names only the metric, so it is compared
on the metric alone.

A quality mark, a restore and a deviation note carry no guard: they mean the same on the
cell whatever its metric or unit.

## Single reversal amendment (2026-11-07)

Decided 2026-11-07 for #1758. An action is reversed at most once, whatever the
idempotency keys of the requests. A reversal locks the action row before it checks the
action is applied, so a second reversal waits for the first to commit and is refused
with `409`. The database allows one applied `reverse_action` per reversed action and
refuses a recorded reverser on an action that is not `reversed`.

## Reverser pair amendment (2026-11-07)

Decided 2026-11-07 for #1820. A committed action is `reversed` exactly when it names its
reverser. A deferred constraint trigger refuses, at commit, a `reversed` action with no
`reversed_by_action_id`, so a remap reversal may still mark its action `reversed` before
the reprocess and record the reverser after it, within one transaction.

## Orphaned action state amendment (2026-11-07)

Decided 2026-11-07 for #1840. An orphan keeps its `applied` status. "Replay on reprocess"
replays every non-reversed action, so a later reprocess whose file holds the target again
replays the orphan and puts the correction back on its row; a terminal status would drop
that correction for good. The curation history reports each action's `replay_outcomes`,
read from its outcome rows ("Replay outcomes"): one `{data_source_id, outcome,
orphan_reason}` for each data source reprocessed while the action was applied, in
`data_source_id` order. The list is empty when no reprocess has replayed the action. The history shows an
applied action with an `orphaned` outcome as applied and orphaned.

An orphan can be reversed. The reversal goes through the ordinary reversal command: it
records a `reverse_action`, and the orphan becomes `reversed` and names it. A reversal
treats each target by the action's outcome on the target's data source:

- `orphaned`: the target is skipped. The action replays none of its targets on that
  source, so it holds no override there to undo.
- `replayed`, or no outcome because the source was not reprocessed since the action: the
  target must hold a point, or the reversal is refused as not found. A value is restored
  only to a point on the metric and unit its before-state names ("Value edit guard").

A reversal whose targets are all skipped still retires the action, without changing any
point. A reversed orphan is never replayed again, so it stays retired even when a later
reprocess brings its targets back.

## Terminal action status amendment (2026-11-08)

Decided 2026-11-08 for #1912. A curation action's only status move is `applied` to
`reversed`; `reversed` and `failed` are terminal. `fermplot_guard_curation_action_status`
(revision `terminal_guards_20261108_01`) refuses every other move, and any change to a
recorded `reversed_by_action_id`, with SQLSTATE `23514`. A remap reversal still marks its
action `reversed` before it records the reverser. Its failure path rolls the savepoint
back before it restores `applied`, so the database never sees `reversed` to `applied`.
Deleting a reversal alone is refused at once, since its `SET NULL` clears a recorded
reverser; deleting a workspace's actions in one statement, as the demo reset does, still
commits.

## Curation status guard lists its one move (2026-11-08)

Decided 2026-11-08 for #1931. Revision `guard_allowlists_20261108_01` replaces
`fermplot_guard_curation_action_status` so it allows a status change only from `applied`
to `reversed` and refuses every other change, including one to a status added to the
vocabulary later, with SQLSTATE `23514` and the message `curation action <id> cannot move
from <old> to <new>`. An update that keeps the status, such as a remap reversal recording
its reverser, passes the status check. The reverser rule is unchanged. The writers are
`services/correction_service.py` and `services/curation/remap_handler.py`; each moves an
action only from `applied` to `reversed`, and `failed` is only ever inserted.

## Channel rows

A generation stores each channel of a time-series source in `measurement_channels`: one row
for each acquisition segment, or several rows (`chunk_no`) when the channel has more than
about 100,000 points (`CHUNK_POINTS`, `services/measurement_channels.py`). The point at
array position `i` is the source cell (`data_source_id`, `column_name`, `row_index[i]`).
The retained file is the raw form of each point.

- `time_hours`, `value` and `row_index` have one element for each point. A numeric
  `value` uses the canonical unit `unit_id`. `value` can contain a NULL entry, such as
  for a blank instrument cell. For that point, its `value_condition` records why.
- `ts_utc` is NULL when time is projected from the run origin, and the reader derives each
  instant (`run-data.md`, "Channel read boundary").
- `quality` and `value_condition` hold codes that index `CHANNEL_QUALITY_CODES` and
  `CHANNEL_VALUE_CONDITION_CODES`. NULL quality means every point is `good`.
  NULL value condition means every point is `finite`.
  Where `value_condition` is NULL, every `value` is a finite number.
- `flag_detail` holds the validation flags, keyed by row index.
- The metric, the units, `unit_evidence` and `unit_review` are stored once for the row.
- `point_count`, `first_time_hours`, `last_time_hours`, `min_value`, `max_value` and
  `last_value` let a list read a channel without its arrays.

## Point overrides (2026-11-16)

Decided 2026-11-16 for #2137. Channel rows (`measurement_channels`) hold a generation as
ingestion wrote it. What curation did to a point is held apart, in
`measurement_point_overrides`, and applied when the point is read.

### What an override holds

A row is what one curation action set on one source cell: `curation_action_id` and the
cell `(data_source_id, column_name, row_index)`, the identity of "Stable correction
identity". It names no generation, so it outlives a reprocess. Curation writes nothing
else: a point's curated state is its channel row with these rows applied.

Curation changes two fields of a point, and the row has one nullable column for each:

| Column | Set by | Meaning of NULL |
| --- | --- | --- |
| `quality` | `mark_invalid` (`bad`), `mark_suspect` (`suspect`), `restore_quality`, and the `reverse_action` of one of them | the action left the quality alone |
| `value` | `edit_value`, and the `reverse_action` of one | the action left the value alone |

A row sets one of them. `value` is finite and in the channel's canonical unit.
A `reverse_action` sets the field the action it reversed set, to that action's
before-state, and leaves the other field as later actions left it: the reversal of a
quality mark does not undo a later value edit, and the reversal of a value edit does not
undo a later quality mark. Its after-state records the point as the reversal left it.

Nothing else is stored, because curation changes nothing else:

- **Value condition.** An edit writes a finite number and an unavailable point cannot be
  edited, so a finite point stays finite. A point's value condition is always its channel's.
- **Exclusion.** A point is excluded by its quality: `bad` is outside the default quality
  set (`docs/contracts/run-data.md`, "Delivered quality semantics (2026-09-04)"). There is
  no second exclusion state.
- **Text and JSON values.** Channel rows are numeric.
- `add_deviation_note` and `remap_metric` set no point field and hold no override.

### Several overrides of one point

An action holds at most one row per point; any number of actions may hold a row for the
same point. A reader takes the rows whose action is `applied`, in the order replay uses,
`(curation_actions.created_at, curation_actions.id)`, and lets each non-NULL column
replace what came before. So each field of a point is the one the latest applied action
that set it left, and the channel's own where none did. An action's `created_at` is the
database wall clock at the moment the action is written, after its command holds the data
sources of its points, and not the start of its transaction. A command holds them
`FOR SHARE` and takes a transaction advisory lock for each of them. So two corrections of
one data source, and a correction and a reprocess (which holds the source `FOR UPDATE`),
run one after the other, and the later one reads the earlier one's result as its
before-state. A reprocess writing its generation, which takes the source `FOR SHARE` in
the measurement lineage trigger, does not wait for a correction. So "latest" is the
action that applied last, also when its command began first and waited. A reversal holds
the action it retires `FOR NO KEY UPDATE` before it holds the sources, so a reprocess that
holds a source and writes a row referencing the action does not wait for the reversal.

A `reversed` action's rows are not read; the `reverse_action` that retired it holds the
restored field. An orphan ("Orphans") replays none of its targets on its source, so it
holds no rows there until a reprocess of the source replays it again.

### Lineage

The row's `workspace_id` is part of both its reference to the action and its reference to
the data source, so the three are in one workspace. Deleting the action or the data source
deletes the row.

### Source values and the mapping on a channel row

`measurement_channels.metric_mapping_id` names the mapping the generation was normalized
by. The mapping is one of the channel's own data source. The column is never rewritten:
the database refuses, at commit, a transaction that deletes a mapping and leaves a channel
row naming it. A reprocess deletes the source's unconfirmed mappings and replaces the
generation that named them in one transaction, and deleting a data source removes both.

`measurement_channels.source_value` holds each point's value as the source reported it, in
`source_unit_id`, with NULL where the cell held no number. It is stored only where the
source unit differs, and `source_unit_id` against `unit_id` is the record of that:

| `source_unit_id` and `unit_id` | `source_value` | Reported value of a point |
| --- | --- | --- |
| either is NULL, or they are equal | NULL (the database refuses an array) | its `value`, where its value condition is `finite` |
| both set and different | an array | the array's element |
| both set and different | NULL | not stored: the row predates the writer |
