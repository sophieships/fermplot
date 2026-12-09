# Measurement Read/Write Contract

This contract covers the readings of time-series sources. It says where ingestion stores
each reading, which stored form each reader uses, and how a curation changes what readers
see. The section "Samples and assay results" covers assay results.

## Stored forms

Ingestion puts a reading in the channel row of its channel ("Channel rows") when its
column has a metric mapping. The mapping must keep the column and name a metric. A
reading whose unit state is in `UNCURATABLE_UNIT_STATES` gets no place. Plots, exports, comparison,
response jobs and the quality review listing read the channel rows with the overrides of
"Point overrides" applied. Ingestion also keeps one per-reading table for each layer
(`measurements_raw`, `measurements_normalized`, `measurements`). None of these readers
reads them.

## Channel rows

Ingestion stores each channel of a time-series source in `measurement_channels`, with
one row per acquisition segment. A large segment uses several numbered chunks
(`chunk_no`). A chunk boundary keeps readings from the same source row together.
Each reader applies its own selection rules. The reading at array position `i` is the
source cell (`data_source_id`, `column_name`, `row_index[i]`). The retained file holds
the raw form of each reading. See [ADR-0004](../adr/0004-channel-rows.md).

- `time_hours`, `value` and `row_index` have one element for each reading. A numeric
  `value` uses the row's stored unit, `unit_id`, when present. For a metric with no
  canonical unit, normalization keeps the resolved source unit. See
  [Time-series unit normalization](metric-identity.md#dimensional-compatibility).
  A NULL `value` means the reading has no number. Its `value_condition` records why.
  NULL `value_condition` means every reading has a finite value.
- A reader uses stored UTC instants when present. For projected time, it uses the run
  origin plus the elapsed hours when both exist. Otherwise the instant is unavailable.
  See [Channel read boundary](run-data.md#channel-read-boundary).
- `flag_detail` holds the validation flags from the normalized readings, keyed by
  source row index as a string.
- Each row holds the metric, units, `unit_evidence` and `unit_review` once.
- `point_count`, `first_time_hours` and `last_time_hours` summarize the readings in a
  row. `min_value`, `max_value` and `last_value` summarize its finite values. A listing
  can read these fields without loading the arrays.

Point curations leave channel rows unchanged. Three programs update existing channel
rows after ingestion (`workspace-writer-inventory.md`, "Measurement writers"):

- A change of the run's time origin recalculates `time_hours` and the time summaries of
  a channel with absolute times, and keeps `ts_utc`. For a channel with relative times
  it clears `ts_utc`, so reads follow the projected-time rule above.
- A unit review writes `unit_review`.
- The unit-evidence operator command writes `unit_evidence`.

## Quality and validation flags

Quality has three values: `good`, `suspect` and `bad` (`QUALITY_VALUES`,
`core/quality.py`). CHECK constraints keep these three values on `measurements`,
`measurements_normalized`, `measurement_point_overrides` and `assay_results`. The channel row's `quality`
codes index the same list. NULL channel `quality` means every reading is `good`.

Ingestion gives each reading `good` or `suspect`. A unit conversion failure gives
`suspect`. The rule registry (`services/quality_rules/registry.py`) says which rules
can mark a reading `suspect` and why. The physical range and impossible-value rules
do so at severity `warn` or `error`. Threshold, flatline, spike, warm-up and checks
for unusual rates of change are advisory at every severity. They attach flags
and leave the reading's quality as it was.

A scientist can declare or replace the run's inline pH calibration at
`PUT /api/runs/{run_id}/ph-calibration` with an `Idempotency-Key`. The declaration
lists at least two distinct buffer pH values. `GET` returns the buffers in ascending
order or null before a declaration. Changes record both buffer lists in the run's
audit history and advance its data revision. An identical declaration leaves the revision
unchanged.

Rule `ph_outside_calibrated_span` v1 attaches the advisory note
`outside_calibrated_span` to a finite inline pH reading strictly below the lowest
buffer or above the highest. The note carries `lower_ph` and `upper_ph` as decimal
strings. The current declaration in the read snapshot governs the run's inline pH
series. A run without a declaration supplies no note. The rule leaves the reading's
quality and eligibility unchanged.

Use thresholds for supported ranges. A threshold configures a finite `min`,
`max`, or both. A reading that crosses a threshold gets a `below_threshold` or
`above_threshold` flag with the value and the crossed bound in `params`.
The optional `message` supplies the flag text. See the seeded values in
[Physical validation bounds](metric-identity.md#physical-validation-bounds).

A configured rule with no severity uses `info`. A metric with no configured rules
gets a physical range check at severity `warn`.

Assay quality starts with the instrument report, the imported quality column, or
the quality recorded with a manual result. The single-value rules (`impossible`,
`range` and `threshold`) evaluate each finite, uncensored value during entry,
ingestion, correction and reprocessing. They use the canonical value when the metric
defines a canonical unit and the reported value otherwise. The series rules (`spike`,
`flatline` and `warmup`) apply only to channels because assay sampling is sparse.
Assays use the same parameters, flags and severity policy as channels. A rule
that removes a reading changes `good` to `suspect` and preserves the reported
quality for later evaluation.

A revision to a metric's quality rules, physical range bounds, or canonical unit
refreshes existing independent assay flags and quality. The refresh runs in the
revision transaction. Channel flags refresh when ingestion reprocesses their source.

A validation flag is an object with these four keys:

```
{rule, severity, message, params}
```

`severity` is `info`, `warn` or `error`. A reading can have several flags. The CHECK
function `fermplot_validation_flags_are_valid` keeps this shape on the
`validation_flags` columns of `measurements_normalized` and `assay_results`.
Ingestion copies each normalized reading's quality to its curated row and into the
`quality` codes of its channel row. Readers take the quality and flags from the channel
row.

Channel rules and the duplicate-time check read the readings of one group as arrays in time
order (`RulePoints`, `services/quality_rules/base.py`). A group is one acquisition,
metric, unit and native time frame. A flag names a reading by its position in these
arrays. A reading whose time comes from the run origin
stays in the relative frame, also when it has a UTC time. The duplicate-time check
gives a repeated relative time `suspect` with a `duplicate_timestamp` warning, whatever
the rule configuration of the metric. The arrays hold time in hours and each value in its
stored unit. Ingestion puts only the readings that hold a number into the arrays.

In a plain CSV, two readings in one metric column at the same absolute instant make
the parser refuse the file. Ingestion reports `duplicate_timestamp` before staging any
rows. See [Duplicate timestamps](source-interpretation.md#duplicate-timestamp-amendment-2026-09-04).

## Quality review listing

The quality review listing, `GET /api/data/normalized`, reads one run. It returns one
entry with its source cell for each channel reading that has elapsed time and passes
the request filters.
`value_numeric`, `quality` and `validation_flags` are the values that ingestion stored.
`curated_value_numeric` and `curated_quality` give the same reading with its overrides
applied. The `quality` filter applies to `curated_quality`. A curation target
picker labels each reading with its curated value and quality. A column without a
channel row, such as one whose unit did not resolve, has no entry. A reading with no
number has a null `value_numeric` and `curated_value_numeric`.

`GET /api/runs/{run_id}/flagged-points` lists the channel readings that are `suspect` or
`bad` after point overrides. It uses offset paging and orders by metric code, then by
elapsed hours, with readings without elapsed hours last within their metric. Each row
gives the source cell, metric, elapsed hours, effective value and quality. It also gives
the ingestion validation flags and the latest applied curation that set the quality, if any.
The request can select a source cell by `data_source_id`, `column_name` and `row_index`.
The Runs list and Dashboard link to this list on the run's Quality tab. A metric link
there opens Data with the selected reading visible and reads one hour of its metric
centered on its elapsed time. The chart uses the same window, includes invalidated
points for a `bad` reading, and applies its usual unit eligibility rules.

## Curations

A scientist curates readings through the routes under `/api/curation/`
(`api/endpoints/curation.py`). Each route requires an `Idempotency-Key` and runs on the
scoped command runner. Each curation is one row in `curation_actions`.

| `action_type` | What it does |
| --- | --- |
| `mark_invalid` | sets the quality of the named readings to `bad` |
| `mark_suspect` | sets the quality of the named readings to `suspect` |
| `restore_quality` | sets the quality of the named readings to `good` |
| `edit_value` | sets the value of one reading |
| `add_deviation_note` | records a note and changes no reading |
| `remap_metric` | requests a mapping for one column and reprocesses the source ("Metric remap") |
| `reverse_action` | retires an earlier curation ("Reversal") |

All user commands that change point quality or value use `CorrectionService`. A quality
mark or value edit writes overrides ("Point overrides"). A deviation note and a metric
remap write no override.

A synchronous point correction advances the data revision once per run whose point
state changes. A matching receipt replay returns the action's current state and the
current revisions of the runs the correction changed.

`POST /api/curation/measurements/edit-value` takes one reading and one finite
`value_numeric`. fermPlot refuses an edit of a reading with no number with
`422 {"detail": {"code": "value_kind_change"}}` and changes nothing.

### Value edit guard

A source cell names no metric and no unit. A remap can change either while the cell
stays the same. So a value edit also sends
`measurement_type_id` and `unit` exactly as the quality review listing gave them for the
reading (`unit` may be null). The edit reads the reading after it holds the source. If
the metric or the unit of the reading differs from the one sent, fermPlot refuses the edit
before any write with:

```
409 {"detail": {"code": "point_channel_changed", "message": ..., "measurement_type_id": ..., "unit": ...}}
```

The body names the current metric and unit of the reading. fermPlot records no curation
and writes no override. This covers an edit sent from a listing read before a remap, and
an edit that waited behind the reprocess of a remap. The status is `409` because the
request is well formed and the stored state has changed. `412` stays for an `If-Match`
precondition. fermPlot checks the metric and the unit before it checks for a number.

Each snapshot that a curation records holds the `measurement_type_id` and the `unit` of
the reading. Replay orphans a value edit when a target's metric or unit differs from
its snapshot (`channel_changed`, "Orphans").

A snapshot without `unit` predates that field, and fermPlot compares it on the metric
alone. A quality mark, a quality restore and a deviation note have no guard. They mean
the same on the cell whatever its metric or unit.

## Stable correction identity

A curation names each reading by its source cell, `(data_source_id, column_name,
row_index)`: the column and the row of the reading in the retained file. The curation
requests take cells as `points`, or as `point` for a value edit. The quality review
listing returns the cell of each reading it lists. A cell that names no stored reading
in the caller's workspace gets `404`.

- `target_identity` holds the cell of each reading as
  `{"kind": "measurement", "primary": {data_source_id, row_index, column_name}}`. A cell
  is unique within one generation of a source and names no generation.
- `time_hours` is never part of the identity, because a change of the time origin
  moves it.
- `before_state` and `after_state` hold one snapshot for each reading: its cell,
  `quality`, `value_numeric`, `measurement_type_id`, `measurement_type_version` and
  `unit` (`MeasurementSnapshot`, `services/audit_snapshots.py`).
- `affected_count` in the response counts measurement targets. A response for a legacy
  curation can contain measurement row IDs from the stored snapshots.

A metric remap holds an identity of `kind` `column`, which names a column and no row.

fermPlot rejects a stored reading identity whose fields do not hold the values that the
shape requires (`identity_cell`, `services/curation_target_identity.py`).
`primary.data_source_id` must be a UUID, `primary.row_index` a non-negative integer and
`primary.column_name` a string. The message names the field and the value. An identity
with another `kind` or with no `primary` gets the message
`Curation target identity names no source cell`. A reversal answers `422` with the
message, so the caller does not take it for a deleted reading. Replay checks a remap's
`column` identity. For other eligible curations, it checks `measurement` identities
that name the current source or lack a source ID. If replay rejects one, it orphans the
curation with `identity_rejected` ("Orphans").

## Point overrides

Point curations leave channel rows unchanged. `measurement_point_overrides` holds what
each point curation set on a reading, and readers apply it when they read the reading.

### What an override holds

A row is what one curation set on one source cell: `curation_action_id` and the cell
`(data_source_id, column_name, row_index)`, the identity of "Stable correction identity".
It names no generation, so it outlives a reprocess. The curated state of a reading is its
channel row with these rows applied.

A curation changes two fields of a reading, and the row has one nullable column for each:

| Column | Set by | Meaning of NULL |
| --- | --- | --- |
| `quality` | `mark_invalid` (`bad`), `mark_suspect` (`suspect`), `restore_quality` | the curation left the quality alone |
| `value` | `edit_value` | the curation left the value alone |

A row sets one of them, and `chk_measurement_point_overrides_sets_a_field` refuses a row
that sets neither. `value` is finite and in the channel's stored unit.

A curation changes nothing else, so an override holds nothing else:

- **Value condition.** An edit writes a finite number, and fermPlot refuses an edit of a
  reading with no number. Thus the value condition of a reading is always its channel's.
- **Exclusion.** Quality alone excludes a reading: `bad` is outside the default quality
  set. See [Quality selection](run-data.md#quality-selection). There is no second
  exclusion state.
- **Text and JSON values.** Channel rows hold numbers only.
- `add_deviation_note` and `remap_metric` set no field and hold no override.

### Several overrides of one reading

A curation holds at most one row for each reading. Any number of curations can hold a row
for the same reading. A reader takes the rows whose curation is `applied`, in the order
that replay uses, `(curation_actions.created_at, curation_actions.id)`. Each non-NULL
column replaces what came before. So each field of a reading is the one that the latest
applied curation that set it left, or the channel's own where none did.

`created_at` is the moment fermPlot writes the curation, after its command holds the
sources of its readings (`lock_cell_sources`, `services/curation/points.py`). Two
point curations of one source run one after the other. The later one reads the earlier
one's result as its before-state. Reprocess can stage a generation while a correction
holds the source. Generation replacement and replay wait for that correction. Replay
can still write references to an action while a reversal waits for the locked source.

Readers skip the rows of a `reversed` curation. An orphaned curation holds no rows on its
source until a later reprocess of the source replays it ("Orphans").

### Lineage

The `workspace_id` of the row is part of its reference to the curation and of its
reference to the source. So all three are in one workspace. Deleting the curation or the
source deletes the row.

## Reversal

A scientist reverses a curation with `POST /api/curation/actions/{action_id}/reverse`.
The reversal records a `reverse_action` that names the reversed curation. The reversed
curation becomes `reversed` and names its reverser in `reversed_by_action_id`. The
transaction that records a curation or reversal also writes its required audit entry.
Each audit snapshot over 10 KiB holds a preview and its original length. See
[Audit trail](workspace-writer-inventory.md#audit-trail). The reversal of a
`remap_metric` curation is a queued job ("Metric remap"). Every other
reversal runs at once and answers `200` with the reversal.

- fermPlot refuses the reversal of a `reverse_action` with
  `409 curation_action_not_reversible`. Other curations outside `applied` get
  `409 curation_action_not_applied`.
- The reversal of a deviation note retires it and changes no reading.
- Competing immediate reversals with distinct keys lock the curation in turn. If the
  first commits its reversal, the next to acquire the lock gets
  `409 curation_action_not_applied`. A remap reversal can get
  `409 ingestion_already_active` before locking the curation.
- The database allows at most one applied `reverse_action` for a curation. At commit,
  a curation is `reversed` exactly when it names its reverser.

A point reversal validates the stored target identities before it reads the curation's
outcome for each source ("Replay outcomes"):

- `orphaned`: the reversal skips the target. The curation holds no override on that
  source to undo.
- `replayed`, or no recorded outcome on the source:
  the target must hold a reading. Otherwise fermPlot refuses the reversal with `404`.

A point reversal retires the original curation and leaves the override rows in place.
Each field then shows the latest applied override, or the stored value or automatic
quality when no applied curation sets it. The reversal records those effective readings
in its after-state.

A reversal that skips all its targets still retires the curation and changes no reading.
Replay skips a `reversed` curation, so a reversed orphan stays retired even when a later
reprocess brings its targets back.

### Curation status

The only status move of a curation is from `applied` to `reversed`. `reversed` and
`failed` are terminal. The database returns SQLSTATE `23514` for a forbidden status
move or a change to a recorded `reversed_by_action_id`. For a forbidden move, the
message names the action and both statuses.

Deleting a reversal alone fails at once, because its `SET NULL` clears a recorded
reverser. Deleting all curations of a workspace in one statement, as the demo reset does,
still commits.

## Replay on reprocess

A reprocess applies the curations of its source again to the new generation
(`services/curation_replay.py`). Replay takes each `applied` curation whose
`target_identity` names the source and whose type is one of these: `mark_invalid`,
`mark_suspect`, `restore_quality`, `edit_value`, `remap_metric` and `reverse_action`.
It takes them in `(created_at, id)` order. Replay skips a deviation note, a `failed`
curation and a `reversed` curation.

- Replay runs in the reprocess transaction, after the new generation replaces the old
  one and before the job completes.
- Replay finds each reading through `target_identity`. It first deletes the overrides
  of the curation on the source, also when the curation then becomes an orphan. It
  writes them again from the after-state only when the curation sets quality or value
  and every target on the source passes the checks. A historical reversal's override
  rows disappear when replay next processes the reversal on that source.
- A `remap_metric` curation replays when its column is in the new generation. Replay
  records the outcome and writes no override for it.
- A value edit replays only when each target column matches the metric and any unit
  named in its after-state. Otherwise replay orphans it with `channel_changed`.
- A curation that waited behind a reprocess of the same source applies to the new
  generation when the cell is still there. A value edit also needs the metric and unit
  that it names ("Value edit guard").
- Replay records the outcome of each curation on the source ("Replay outcomes"). It
  also adds a `curation_replayed` or `curation_orphaned` audit entry. The key is
  `<job>:<attempt>:<event>:<action>`. A repeat of the same event for that curation
  in the same attempt adds no entry. If both events occur, each keeps its own entry.
  A failed audit insert fails the replay with the database error, whatever `AUDIT_STRICT`
  is.
- A `remap_metric` job triggers replay like any other reprocess. The `curation_replay`
  step of the job lists the replayed and the orphaned curation ids.

### Orphans

Replay orphans a curation on a source when it cannot apply the curation there. Example:
the new file has lost the column or the row that the curation named. The outcome of the
curation on that source is then `orphaned` ("Replay outcomes"). The audit entry
`curation_orphaned` names the curation, `orphan_reason` and `rejected_identity`. The job
result holds the warning `curation_orphaned: <ids>`, which lists the orphaned curations.

Each orphan gets an outcome row and an audit entry. A reprocess never refuses because
curations exist. An orphan keeps the status `applied`. A later reprocess can replay it
when all its targets on that source pass the replay checks. Replay then restores the
overrides for a point curation.

| `orphan_reason` | The curation is an orphan because |
| --- | --- |
| `target_missing` | a target column or row holds no reading in the new generation |
| `identity_rejected` | fermPlot rejects a stored target identity; `rejected_identity` holds the message, and is null for every other reason |
| `after_state_names_no_cell` | replay cannot build the after-state, and at least one recorded snapshot object lacks `row_index` |
| `after_state_incomplete` | the after-state holds no snapshot, or no quality, for a target cell |
| `channel_changed` | the curation sets a value, and a target column fails the after-state comparison in "Value edit guard" |

A curation with `after_state_names_no_cell` holds no override on that source after
reprocess. Readers still apply any overrides from other applied curations to the new
generation.

### Replay outcomes

`curation_replay_outcomes` holds one row per curation and source that replay processes.
A deviation note has no row. Each row holds the last ingestion job to process that
curation on the source, `outcome` (`replayed` or `orphaned`) and `orphan_reason`.
`orphan_reason` is NULL exactly when the curation replayed. Replay writes the row and
any overrides in the same transaction. The next replay of that curation on the source
replaces the outcome. A reversed curation keeps the rows it had at reversal.

The curation history (`GET /api/runs/{run_id}/curation-actions`) reports the
`replay_outcomes` of each curation. It gives one `{data_source_id, outcome,
orphan_reason}` for each row, in `data_source_id` order. The list is empty when the
curation has no outcome row. The history can show an applied curation with an
`orphaned` outcome. Point reversal also reads these rows. See the writer inventory's
[Audit trail](workspace-writer-inventory.md#audit-trail) for audit access.

The `workspace_id` of the row is part of its reference to the curation and to the source.
Its job is one of the jobs of the source. So all four are in one workspace. Deleting the
curation, the source or the job deletes the row.

### Empty reprocess

A reprocess whose new generation holds no curated reading replaces nothing and replays
nothing. It stops before the replay lock with a coded permanent input error, and the whole
attempt rolls back (`_require_curated_generation`, `services/ingestion_pipeline.py`). The
prior generation, its curations and their targets stay as they were. Replay neither
replays nor orphans them. [Empty generation](ingestion-worker.md#empty-generation) gives
the codes and the state after the rollback.

### Crash boundary

Replay runs inside the science transaction. A crash after replay and before commit leaves
the prior generation and its curations current. A reprocess job with attempts remaining
can retry. A successful retry publishes the replayed state with one data revision
increase. See [Metric remap](#metric-remap) for the single-attempt exception.

## Metric remap

A scientist requests a mapping for a column with
`POST /api/curation/metric-mappings/{mapping_id}/remap` or
`POST /api/curation/data-sources/{data_source_id}/columns/remap-metric`. The reverse route
reverses a `remap_metric` curation. fermPlot admits each of these on the scoped command
runner and queues one ingestion job. It answers `202` with a command receipt. The result
of the receipt is `{"kind": "ingestion_job", "id"}`, and its `Location` is
`/api/ingestions/{job_id}`.

- Admission refuses more than one of `unit_id`,
  `unit_symbol` and `clear_unit`, an inactive metric, or an unknown unit. It refuses an
  unconfirmed mapping unless the request confirms it.
- A reversal needs an applied remap with a recorded source and a before-mapping that
  still exists in the workspace. The worker restores that mapping before it reprocesses.
  It marks the original remap reversed before replay and records its reverser before
  commit. This keeps the original remap out of replay. If the reversal fails, rollback
  leaves the original remap `applied`.
- Admission refuses a source with active ingestion work with
  `409 ingestion_already_active`.
- Admission queues one job and its audit entry. It changes no mapping, reading,
  curation or data revision.
- `Idempotency-Key` is required, and the receipt is the replay record. The scoped runner
  serializes requests with the same key, workspace, principal and operation. It returns
  `409 command_busy` when a request runs out of time waiting for the lock. A caller
  with live access can repeat the same route target and validated body under that key.
  The reply returns the same receipt with `Command-Replayed: true` for any job state.
  The replay queues nothing. The same key with another target or body gets
  `409 idempotency_key_mismatch`.

The [command budget](workspace-writer-inventory.md#workspace-commands) covers admission.
The [ingestion lease](ingestion-worker.md#lease-and-claim) covers the worker attempt.

See [Remap jobs](ingestion-worker.md#remap-jobs) for the single-attempt rule. The worker
reprocesses the source with the requested mapping even when the metric and unit stay the
same. On success it replaces the channel rows. The mapping, the new generation with
curation replay, the curation and one data revision increase commit together.

A failure inside the science savepoint of the handler keeps a `failed` curation and
records its ID on the job. When a database error escapes
the handler, the worker rolls the attempt back and records a terminal job failure with
no curation. It attempts the `<job>:<attempt>:failed` audit entry.
If that insert fails and `AUDIT_STRICT` is false, the job failure can still commit.
Neither failure changes a data revision.

`GET /api/ingestions/{job_id}` reports the status of the job, `error_code`,
`safe_error_message`, `curation_action_id` and, on success, `result.data_revision`.

## Samples and assay results

The write API and ingestion create `Sample` and `AssayResult` rows. A scientist or
workspace admin can correct a sample or an independent assay result through
`POST /api/samples/{sample_id}/corrections` or
`POST /api/assay-results/{result_id}/corrections`. Each correction requires a reason
and an idempotency key. The command locks the run and advances its data revision once.
Submitting the current value returns a receipt at the current revision and adds no
history entry. Retrying the same command returns its original receipt. Existing
dependent results become stale under the normal freshness rules.
A manual assay records the metric version current at the write. See
[Historical references](metric-identity.md#historical-references).
New manual results on a run share an acquisition by metric and method. Within each
sample in the set, the write assigns consecutive repeat ordinals starting at one.
The database enforces unique ordinals within that sample and requires the method key
on each result to match the set.
Existing manual results keep their acquisitions.
Under the run lock, a manual create checks existing manual results for the sample,
metric, and method. PostgreSQL trims surrounding whitespace and lowercases the method
to compute its key. An omitted or blank method counts as unspecified. A match normally
refuses the write with
`409 assay_result_exists` and `existing_result_id`. If several stored results match,
the refusal names the earliest created result, with ID breaking ties. The Assays form
uses the run listing's `result_id` filter to load the result for **Correct**.
**Add a repeat** submits a create with `add_repeat: true` and records a new result in
the same metric and method set. A correction updates the value of an individual result
and retains its identity and history.

Imported repeat results retain their nullable `aliquot`, `injection`, and
`repeat_ordinal` fields. The generation index enforces one result per ingestion job,
sample, metric, and repeat identity, treating nulls as equal. Each repeat is an
individual observation.
Ingestion and changes to the run's time origin can change these rows. See
[Stable assay generations](ingestion-worker.md#stable-assay-generations-amendment-2026-09-05)
for ingestion and [Operator commands](workspace-writer-inventory.md#operator-commands)
for canonical-unit adoption and scientific readiness.

- Ingestion fills absent sample metadata and attempts an audit entry. If the insert
  fails and `AUDIT_STRICT` is false, the update can still commit. Ingestion rejects
  conflicting physical metadata. When the timestamps match, it keeps the stored elapsed
  hours even if the file supplies different hours.
- `samples.volume_ml` is the broth the sample removed from the vessel, in mL, not the
  volume assayed; it is NULL or greater than 0. `POST /api/runs/{run_id}/samples` sets
  it at creation. An assay CSV sets it from its optional `sample_volume_ml` column, at
  creation or by the fill above when the stored sample has no volume. A different
  volume for a sample that has one is `assay_sample_metadata_conflict` with the field
  `volume_ml`. A fill moves the run's data revision with the rest of the file. A
  sample keeps its identity when corrected. A volume correction accepts a positive
  volume in mL. A time correction replaces the time anchor with elapsed hours, a
  timestamp, or both. On a run with an origin, the timestamp and elapsed hours must
  agree when the caller supplies both.
  With hours alone and a run origin, the command stores the corresponding timestamp.
- The sample read includes `withdrawal_kind` and `kind_origin`. An unstated kind
  uses the versioned default rule. A manual declaration or an explicit sheet label
  records the actor and time. A plain assay CSV can declare a kind with the optional
  `withdrawal_kind` column. An explicit sheet label can replace a defaulted kind.
  A different explicit kind on an uncorrected sample is a metadata conflict.
- A technician can declare the kind at sample creation. A scientist can change it
  at `POST /api/samples/{sample_id}/corrections`. Both routes require an
  `Idempotency-Key` and a kind declaration also requires the current run's
  `If-Match` tag, `"run:<id>:<data_revision>"`. A committed change advances the
  run's data revision.
- A sample can carry a `storage_condition` with a label of up to 255 characters or
  a finite `temperature_c` and its `origin`, either `lab_preset` or `measured`.
  Creation accepts the condition and corrections can replace or clear it. Storage
  never changes the run's process temperature or enters a balance. A calculation
  that requires a measured storage temperature refuses a missing condition, label
  or preset and names the sample.
- A plain assay CSV accepts `sample_storage` and optional `sample_storage_origin`.
  The storage cell is a label when the origin is blank and a Celsius number when
  the origin is `lab_preset` or `measured`. A mapped samples profile can also supply
  the storage condition.
- An assay correction replaces the reported value in the result's recorded unit and
  recomputes canonical conversion evidence. It keeps the unit review while the
  reported unit, metric version and canonical unit stay the same. A numeric correction
  to a censored result changes its bound and keeps its direction. Scientists correct
  a projection at its source reading.
- The current row supplies every current read, including the sample withdrawal.
  `GET` on either correction path returns one observation's history, with its
  `observation_id` and `corrections` in revision order. Each correction records the
  prior and corrected fields, reason, actor, timestamp, and resulting run revision.
  fermPlot keeps conversion evidence with the assay value it describes.
- Assay imports continue to fill missing sample metadata and refuse conflicts on
  uncorrected fields. A corrected time, volume, withdrawal kind or storage condition takes precedence
  over the file for that field. A time correction also governs the raw timestamp and its time zone.
- A generation reset and a generation replacement delete the assay results and import
  links of the generation. During replacement, fermPlot matches a corrected result by
  source, sample and metric. When the reported value, unit and censoring agree, fermPlot
  moves the result to the replacement generation with its ID, effective value and
  evidence. A mismatch refuses the replacement with `assay_corrected_result_conflict`, naming the
  corrected results. A scientist can correct them to match the file before retrying.
  If the file omits a corrected result, fermPlot removes it and records its correction
  history in the deletion audit. The sample keeps its ID across generations.
- A change of the time origin of the run recomputes `sample_time_hours` from
  `sample_ts_utc`.

## Source values and the mapping on a channel row

`measurement_channels.metric_mapping_id` names the metric mapping that ingestion used for
the generation. The mapping belongs to the source of the channel. fermPlot never rewrites
the column. The database refuses, at commit, a transaction that deletes a mapping and
leaves a channel row that names it. A reprocess keeps the confirmed mappings and the
manual mappings of the source. It deletes the other mappings and replaces the generation
that named them in one transaction. Deleting a source
removes both.

`measurement_channels.source_value` holds the value of each reading as the source
reported it, in `source_unit_id`, with NULL where the cell held no number. Ingestion
writes it only where the source unit differs. `source_unit_id` against `unit_id` records
that:

| `source_unit_id` and `unit_id` | `source_value` | Reported value of a reading |
| --- | --- | --- |
| either is NULL, or they are equal | NULL (the database refuses an array) | its `value`, where its value condition is `finite` |
| both set and different | an array | the element of the array |
| both set and different | NULL | unavailable |

## Value-fidelity oracle

The [value-fidelity fixture](fixtures/value-fidelity/README.md) checks ingestion and the
public run-data and comparison reads. The [value-fidelity oracle contract](source-interpretation.md#value-fidelity-oracle)
governs changes to its expectations.
