# Measurement Read/Write Contract

This contract covers the readings of time-series sources. It says where ingestion stores
each reading, which stored form each reader uses, and how a curation changes what readers
see. The section "Samples and assay results" covers assay results.

## Stored forms

Ingestion stores each reading of a generation in up to four places:

- Each parsed reading gets one row in `measurements_raw`, the raw layer, with the row
  and column of the reading in the file.
- A reading gets one row in `measurements_normalized`, the normalized layer, when its
  column has a metric mapping that keeps the column and names a metric. The row holds
  the metric, the unit and the validation flags.
- A normalized reading gets one row in `measurements`, the curated layer as ingestion
  wrote it. It also gets a place in the channel row of its channel ("Channel rows"). A
  reading whose unit state is in `UNCURATABLE_UNIT_STATES` gets neither. No plot, export, comparison or response job reads the three per-reading
tables. These readers, and the quality review listing, read the channel rows with the
overrides of "Point overrides" applied.

## Channel rows

Ingestion stores each channel of a time-series source as channel rows in
`measurement_channels`. Each acquisition segment gets one row. A channel with more than
about 100,000 readings gets several rows, numbered by `chunk_no` (`CHUNK_POINTS`,
`services/measurement_channels.py`). One row of the file never spans two chunks. The
reading at array position `i` is the source cell (`data_source_id`, `column_name`,
`row_index[i]`). The retained file holds the raw form of each reading.

- `time_hours`, `value` and `row_index` have one element for each reading. `value` is in
  the canonical unit `unit_id`. The arrays hold numbers only.
- `ts_utc` is NULL when time comes from the run origin, and the reader derives each
  instant (`run-data.md`, "Channel read boundary").
- `quality` and `value_condition` hold codes that index `CHANNEL_QUALITY_CODES` and
  `CHANNEL_VALUE_CONDITION_CODES`. Each is NULL when every reading is `good` or
  `finite`. Where `value_condition` is NULL, every `value` is a finite number.
- `flag_detail` holds the validation flags, keyed by row index.
- The metric, the units, `unit_evidence` and `unit_review` appear once for the row.
- `point_count`, `first_time_hours`, `last_time_hours`, `min_value`, `max_value` and
  `last_value` let a list read a channel without its arrays.

Curation never writes a channel row. Three programs change a channel row after
ingestion (`workspace-writer-inventory.md`, "Measurement writers"):

- A change of the run's time origin recalculates `time_hours` and the time summaries of
  a channel with absolute times, and keeps `ts_utc`. For a channel with relative times
  it clears `ts_utc`, and readers derive each instant from the current origin.
- A unit review writes `unit_review`.
- The unit-evidence operator command writes `unit_evidence`.

## Quality and validation flags

Quality has three values: `good`, `suspect` and `bad` (`QUALITY_VALUES`,
`core/quality.py`). A CHECK constraint keeps these three values on `measurements`,
`measurements_normalized` and `measurement_point_overrides`. The channel row's `quality`
codes index the same list.

Ingestion gives each reading `good` or `suspect`. It gives `suspect` when a unit
conversion failed, or when a rule flags the reading with severity `warn` or `error`. The
duplicate-time check also gives `suspect`.

A validation flag is an object with these four keys:

```
{rule, severity, message, params}
```

`severity` is `info`, `warn` or `error`. A reading can have several flags. The CHECK
function `fermplot_validation_flags_are_valid` keeps this shape on
`measurements_normalized.validation_flags`. Ingestion copies the quality of each
normalized reading to its curated row and into the `quality` codes of its channel row.
It copies the flags of each reading into `flag_detail` of its channel row. Readers take
the quality and the flags from the channel row.

A rule and the duplicate-time check read the readings of one group as arrays in time
order (`RulePoints`, `services/quality_rules/base.py`). A group is one acquisition,
metric, unit and native time frame. A reading whose time comes from the run origin
stays in the relative frame, also when it has a UTC time. The duplicate-time check
gives a repeated relative time `suspect` with a `duplicate_timestamp` warning, whatever
the rule configuration of the metric. The arrays hold the time in hours and the value in the
canonical unit. Ingestion puts only the readings that hold a number into the arrays. A
rule names a flagged reading by its position in the arrays, never by row index. Two
columns of one metric can put two readings of one group on one row of the file. Rules
never read a stored row; the ingestion pipeline builds the arrays and applies the result.

## Quality review listing

The quality review listing, `GET /api/data/normalized`, returns the stored readings of
one run. It gives one entry, with its source cell, for each reading of each channel
row. It leaves out a reading that has no elapsed time or does not pass the filters of
the request.
`value_numeric`, `quality` and `validation_flags` are the values that ingestion stored.
The `quality` filter applies to that quality. `curated_value_numeric` and
`curated_quality` give the same reading with its overrides applied. A curation target
picker labels each reading with its curated value and quality. A column without a
channel row, such as one whose unit did not resolve, has no entry. A reading with no
number has a null `value_numeric` and `curated_value_numeric`.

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
| `remap_metric` | changes the metric mapping of one channel and reprocesses the source ("Metric remap") |
| `reverse_action` | retires an earlier curation ("Reversal") |

`CorrectionService` (`services/correction_service.py`) writes every curation that names
readings. `RemapHandler` (`services/curation/remap_handler.py`) writes every metric
remap. No other code writes a curation. Only these two and replay ("Replay on
reprocess") write overrides. A quality mark
and a value edit write overrides ("Point overrides"). A deviation note and a metric remap
write no override.

`POST /api/curation/measurements/edit-value` takes one reading and one finite
`value_numeric`. fermPlot refuses an edit of a reading with no number with
`422 {"detail": {"code": "value_kind_change"}}` and changes nothing.

### Value edit guard

A source cell names no metric and no unit. A remap gives the column of the cell another
metric or unit, and the cell stays the same. So a value edit also sends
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
the reading. Replay and reversal compare a value with the metric and unit of its snapshot:

- Replay orphans a curation that sets a value when the column of a target is now on
  another metric or unit (`channel_changed`, "Orphans").
- A reversal that restores a value refuses with the same `409 point_channel_changed` when
  a target is now on another metric or unit. A target on a source that orphaned the
  curation does not count ("Reversal").

A snapshot without `unit` predates that field, and fermPlot compares it on the metric
alone. A quality mark, a quality restore and a deviation note have no guard. They mean
the same on the cell whatever its metric or unit.

## Stable correction identity

A curation names each reading by its source cell, `(data_source_id, column_name,
row_index)`: the column and the row of the reading in the retained file. The curation
requests take cells as `points`, or as `point` for a value edit. The quality review
listing returns the cell of every reading. A cell that names no stored reading in the
workspace of the caller gets `404`.

- `target_identity` holds the cell of each reading as
  `{"kind": "measurement", "primary": {data_source_id, row_index, column_name}}`. A cell
  is unique within one generation of a source and names no generation.
- `time_hours` is never part of the identity, because a change of the time origin
  moves it.
- `before_state` and `after_state` hold one snapshot for each reading: its cell,
  `quality`, `value_numeric`, `measurement_type_id`, `measurement_type_version` and
  `unit` (`MeasurementSnapshot`, `services/audit_snapshots.py`).
- `affected_count` in the response is the number of readings. The response holds no row
  ids.

A metric remap holds an identity of `kind` `column`, which names a column and no row.

fermPlot rejects a stored reading identity whose fields do not hold the values that the
shape requires (`identity_cell`, `services/curation_target_identity.py`).
`primary.data_source_id` must be a UUID, `primary.row_index` a non-negative integer and
`primary.column_name` a string. The message names the field and the value. An identity
with another `kind` or with no `primary` gets the message
`Curation target identity names no source cell`. A reversal answers `422` with the
message, so the caller does not take it for a deleted reading. Replay reads only the
`measurement` identities of its source. When it rejects one, it orphans the curation
with `identity_rejected` ("Orphans").

## Point overrides

Curation never writes a channel row. `measurement_point_overrides` holds what each
curation set on a reading, and readers apply it when they read the reading.

### What an override holds

A row is what one curation set on one source cell: `curation_action_id` and the cell
`(data_source_id, column_name, row_index)`, the identity of "Stable correction identity".
It names no generation, so it outlives a reprocess. The curated state of a reading is its
channel row with these rows applied.

A curation changes two fields of a reading, and the row has one nullable column for each:

| Column | Set by | Meaning of NULL |
| --- | --- | --- |
| `quality` | `mark_invalid` (`bad`), `mark_suspect` (`suspect`), `restore_quality`, and the `reverse_action` of one of them | the curation left the quality alone |
| `value` | `edit_value`, and the `reverse_action` of one | the curation left the value alone |

A row sets one of them, and `chk_measurement_point_overrides_sets_a_field` refuses a row
that sets neither. `value` is finite and in the canonical unit of the channel.

A `reverse_action` sets the field that the reversed curation set, to the before-state of
that curation. It leaves the other field as later curations left it. Thus the reversal of
a quality mark keeps a later value edit, and the reversal of a value edit keeps a later
quality mark. The after-state of the reversal records the reading as the reversal left
it.

A curation changes nothing else, so an override holds nothing else:

- **Value condition.** An edit writes a finite number, and fermPlot refuses an edit of a
  reading with no number. Thus the value condition of a reading is always its channel's.
- **Exclusion.** Quality alone excludes a reading: `bad` is outside the default quality
  set (`docs/contracts/run-data.md`, "Delivered quality semantics (2026-09-04)"). There
  is no second exclusion state.
- **Text and JSON values.** Channel rows hold numbers only.
- `add_deviation_note` and `remap_metric` set no field and hold no override.

### Several overrides of one reading

A curation holds at most one row for each reading. Any number of curations can hold a row
for the same reading. A reader takes the rows whose curation is `applied`, in the order
that replay uses, `(curation_actions.created_at, curation_actions.id)`. Each non-NULL
column replaces what came before. So each field of a reading is the one that the latest
applied curation that set it left, or the channel's own where none did.

`created_at` is the database wall clock at the moment fermPlot writes the curation
(`clock_time()`), after its command holds the sources of its readings. A command holds
them `FOR SHARE` and takes a transaction advisory lock for each of them
(`lock_cell_sources`, `services/curation/points.py`). A reprocess holds the source
`FOR UPDATE`. So two curations of one source, and a curation and a reprocess, run one
after the other. The later one reads the result of the earlier one as its before-state.
A reprocess that writes its generation takes the source `FOR SHARE` in the measurement
lineage trigger, and it does not wait for a curation. So "latest" is the curation that
applied last, also when its command began first and waited. A reversal holds the
curation it retires `FOR NO KEY UPDATE` before it holds the sources. Thus a reprocess
that holds a source and writes a row that references the curation does not wait for the
reversal.

Readers skip the rows of a `reversed` curation; the `reverse_action` that retired it
holds the restored field. An orphaned curation holds no rows on its source until a later
reprocess of the source replays it ("Orphans").

### Lineage

The `workspace_id` of the row is part of its reference to the curation and of its
reference to the source. So all three are in one workspace. Deleting the curation or the
source deletes the row.

## Reversal

A scientist reverses a curation with `POST /api/curation/actions/{action_id}/reverse`.
The reversal records a `reverse_action` that names the reversed curation. The reversed
curation becomes `reversed` and names its reverser in `reversed_by_action_id`. The
transaction that records a curation or a reversal also adds its audit entry, with the
before-state and the after-state. The entry is required: when its insert fails, the
command fails. The
reversal of a `remap_metric` curation is a queued job ("Metric remap"). Every other
reversal runs at once and answers `200` with the reversal.

- fermPlot refuses with `409` the reversal of a `reverse_action` and of a curation that
  is not `applied`.
- The reversal of a deviation note retires it and changes no reading.
- fermPlot reverses a curation at most once, whatever the idempotency keys of the
  requests. The reversal locks the curation row before it checks the status. A second reversal
  waits for the first to commit, and fermPlot then refuses it with `409`.
- The partial unique index `uq_curation_actions_one_applied_reversal` allows one applied
  `reverse_action` for each reversed curation. `chk_curation_actions_reversed_by_status`
  refuses a reverser on a curation that is not `reversed`.
- A committed curation is `reversed` exactly when it names its reverser. The deferred
  constraint trigger `trg_curation_actions_reverser_pair` refuses, at commit, a
  `reversed` curation with no `reversed_by_action_id`. Thus a remap reversal can mark
  its curation `reversed` before the reprocess and record the reverser after it, in one
  transaction.

A reversal treats each target by the outcome of the curation on the source of the target
("Replay outcomes"):

- `orphaned`: the reversal skips the target. The curation holds no override on that
  source to undo.
- `replayed`, or no outcome because no reprocess of the source followed the curation:
  the target must hold a reading. Otherwise fermPlot refuses the reversal with `404`.
  fermPlot restores a value only to a reading on the metric and unit that its
  before-state names ("Value edit guard").

A reversal that skips all its targets still retires the curation and changes no reading.
Replay skips a `reversed` curation, so a reversed orphan stays retired even when a later
reprocess brings its targets back.

### Curation status

The only status move of a curation is from `applied` to `reversed`. `reversed` and
`failed` are terminal. The trigger function `fermplot_guard_curation_action_status`
refuses every other status change with SQLSTATE `23514`. Its message is
`curation action <id> cannot move from <old> to <new>`. It also refuses, with the same SQLSTATE, a change or a removal of a recorded
`reversed_by_action_id`. That message is `curation action <id> keeps its reverser`. An update that keeps the status passes the status
check, such as a remap reversal that records its reverser.

`services/correction_service.py` and `services/curation/remap_handler.py` move a status
only from `applied` to `reversed`. A `failed` curation exists only from its insert. On a
failure, a remap reversal rolls its savepoint back before it restores `applied`. So the
database never sees a move from `reversed` to `applied`.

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
  writes them again from the after-state only when every target on the source passes
  the checks.
- A `remap_metric` curation replays when its column is in the new generation. Replay
  records the outcome and writes no override for it.
- A curation that sets a value (`edit_value`, or the `reverse_action` of one) replays
  only when the column of each target cell has the metric and unit that its after-state
  names. Otherwise replay orphans it with `channel_changed`. A quality mark, a quality
  restore and their reversals replay whatever the metric or unit of the column.
- A curation that waited behind a reprocess of the same source applies to the new
  generation when the cell is still there. A value edit also needs the metric and unit
  that it names ("Value edit guard").
- Replay records the outcome of each curation on the source ("Replay outcomes"). It
  also adds one audit entry for each curation, `curation_replayed` or
  `curation_orphaned`. The audit key is `<job>:<attempt>:<event>:<action>`, so a second
  replay within one attempt leaves one entry. The entry is required: when its insert
  fails, the replay fails with the database error, whatever `AUDIT_STRICT` is.
- A `remap_metric` job triggers replay like any other reprocess. The `curation_replay`
  step of the job lists the replayed and the orphaned curation ids.

### Orphans

Replay orphans a curation on a source when it cannot apply the curation there. Example:
the new file has lost the column or the row that the curation named. The outcome of the
curation on that source is then `orphaned` ("Replay outcomes"). The audit entry
`curation_orphaned` names the curation, `orphan_reason` and `rejected_identity`. The job
result holds the warning `curation_orphaned: <ids>`, which lists the orphaned curations.

Each orphan gets an outcome row and an audit entry. A reprocess never refuses because
curations exist. An orphan keeps the status `applied`. Thus a later reprocess whose file
holds the target again replays the orphan and puts its overrides back. A terminal status
would lose that curation for good.

| `orphan_reason` | The curation is an orphan because |
| --- | --- |
| `target_missing` | a target column or row holds no reading in the new generation |
| `identity_rejected` | fermPlot rejects a stored target identity; `rejected_identity` holds the message, and is null for every other reason |
| `after_state_names_no_cell` | replay cannot build the after-state, and at least one recorded snapshot has no `row_index`: it names a row id from before snapshots named source cells |
| `after_state_incomplete` | the after-state holds no snapshot, or no quality, for a target cell |
| `channel_changed` | the curation sets a value, and the column of a target cell is now on another metric or unit than the after-state names |

A curation with `after_state_names_no_cell` holds no override after the reprocess. Its
readings show the values of the generation until a scientist curates them again. Its
reversal still pairs each target identity with its before-state by position. Replay
records the orphan and does not refuse, because one unreadable curation must not fail
every later reprocess of its source.

### Replay outcomes

`curation_replay_outcomes` holds one row for each curation and each source of its targets
that a reprocess replaced while the curation stood `applied`. The row holds the ingestion
job of the latest such reprocess, `outcome` (`replayed` or `orphaned`) and
`orphan_reason`. `orphan_reason` is NULL exactly when the curation replayed. Replay writes
the row in the transaction that writes the overrides of the curation. A later reprocess of
the source replaces it. A source with no reprocess since the curation has no row. Replay
skips a reversed curation, so a reversed curation keeps the rows that it had at its
reversal.

The curation history (`GET /api/runs/{run_id}/curation-actions`) reports the
`replay_outcomes` of each curation. It gives one `{data_source_id, outcome,
orphan_reason}` for each row, in `data_source_id` order. The list is empty when the curation has no outcome
row. A curation whose only replay orphaned it has one row. The history shows an applied curation with an
`orphaned` outcome as applied and orphaned. A reversal also reads these rows. The audit
entries stay as evidence, and no product read uses them (`workspace-writer-inventory.md`,
"Audit trail").

The `workspace_id` of the row is part of its reference to the curation and to the source.
Its job is one of the jobs of the source. So all four are in one workspace. Deleting the
curation, the source or the job deletes the row.

### Empty reprocess

A reprocess whose new generation holds no curated reading replaces nothing and replays
nothing. It stops before the replay lock with a coded permanent input error, and the whole
attempt rolls back (`_require_curated_generation`, `services/ingestion_pipeline.py`). The
prior generation, its curations and their targets stay as they were. Replay neither
replays nor orphans them. `docs/contracts/ingestion-worker.md`, "Empty replacement
amendment (2026-09-04)", gives the codes and the state after the rollback.

### Crash boundary

Replay runs inside the science transaction. A crash after replay and before commit leaves
the prior generation and its curations current. A retry reaches the replayed state with
one data revision increase.
`test_kill_after_curation_replay_preserves_corrected_canonical_and_retry_converges`
(`backend/tests/test_ingestion_worker_fault_injection.py`) holds a fault-injection
barrier at that point.

## Metric remap

A scientist remaps the metric of a channel with
`POST /api/curation/metric-mappings/{mapping_id}/remap` or
`POST /api/curation/data-sources/{data_source_id}/columns/remap-metric`. The reverse route
reverses a `remap_metric` curation. fermPlot admits each of these on the scoped command
runner and queues one ingestion job. It answers `202` with a command receipt. The result
of the receipt is `{"kind": "ingestion_job", "id"}`, and its `Location` is
`/api/ingestions/{job_id}`.

- Admission refuses what the job would fail on: more than one of `unit_id`,
  `unit_symbol` and `clear_unit`, an inactive metric, or an unknown unit. It refuses an
  unconfirmed mapping unless the request confirms it.
- A reversal needs an applied remap with a recorded source and a before-mapping that
  still exists in the workspace. The worker restores that mapping before it reprocesses.
- Admission refuses a source with active ingestion work with
  `409 ingestion_already_active`.
- Admission queues one job and its audit entry. It changes no mapping, reading,
  curation or data revision.
- `Idempotency-Key` is required, and the receipt is the replay record. Two requests with
  the same key, workspace, principal and operation run one after the other. A repeat
  with the same route target and body answers the same receipt with
  `Command-Replayed: true`, whatever the state of the job, and queues nothing. The same
  key with another target or body gets `409 idempotency_key_mismatch`.

The job runs once (`SINGLE_ATTEMPT_KINDS`, `workers/ingestion.py`). On success, the
mapping change, the new generation with curation replay, the curation and one data
revision increase commit together. Any failure is terminal, and neither the worker nor
an operator retry applies it later. A failure inside the science savepoint of the handler
keeps a `failed` curation. When a database error leaves that savepoint, the worker
rolls the attempt back. It then records the terminal job failure and the audit entry
`<job>:<attempt>:failed`, and keeps no curation. Neither failure changes a data
revision.

`GET /api/ingestions/{job_id}` reports the status of the job, `error_code`,
`safe_error_message`, `curation_action_id` and, on success, `result.data_revision`. The
15 s statement budget of the command runner covers admission only. The ingestion lease
bounds the job.

## Samples and assay results

No user command edits or deletes a single `Sample` or `AssayResult` row after fermPlot
writes it. The write API and ingestion create these rows. Curation covers readings only.
Three system steps change these rows, as `docs/contracts/ingestion-worker.md`, "Stable
assay generations amendment (2026-09-05)", defines them:

- Ingestion fills absent sample metadata with an audit entry and rejects conflicting
  values.
- A generation reset and a generation replacement delete the assay results and import
  links of the generation, never a sample.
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
| both set and different | NULL | not stored: the row predates the writer |

## Value-fidelity oracle

`docs/contracts/fixtures/value-fidelity/` is the value-fidelity oracle. It covers the raw,
normalized and curated layers and the public run-data and comparison reads.
`backend/tests/test_value_fidelity.py` compares ingestion with `expected.json`. A developer
regenerates `expected.json` with the committed script, through the real upload and
ingestion path, against a test database that the developer names. A commit that changes
`expected.json` names, in its message, the contract section that requires the new values.
