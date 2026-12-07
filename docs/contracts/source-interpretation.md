# Source Interpretation Contract

**Status:** Locked on 2026-08-30
**Related contracts:** `docs/contracts/run-data.md`,
`docs/contracts/run-comparison.md`, `docs/contracts/metric-identity.md`

This contract governs how an uploaded source file's own coordinates — its clock
and its time origin — become the canonical scientific coordinates that every
downstream read, plot, reduction, and comparison uses. It sits upstream of the
run-data and comparison contracts: those define what is returned for a given
`time_hours` or `ts_utc`, this one defines what those values mean.

The sections below record decisions taken on 2026-08-30 that adopt the
2026-08-29 external audit's recommended semantics.

## Timestamp interpretation

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation.

- A naïve source timestamp is localized in the upload's validated IANA timezone
  and then converted to UTC. That validated zone, not the server's zone and not
  an implicit UTC, is the interpretation authority for every naïve value in the
  file.
- An offset-aware source timestamp preserves the instant it already names. Its
  offset is honored as written; the upload timezone does not re-localize it.
- A local time that does not exist in the upload timezone — the skipped hour of
  a DST spring-forward transition — is rejected. It is not silently shifted
  forward, backward, or coerced to UTC.
- A local time that is ambiguous in the upload timezone — the repeated hour of a
  DST fall-back transition — is rejected unless the source itself supplies an
  offset that disambiguates it. Neither the earlier nor the later instant may be
  chosen by default.
- A timestamp whose instant, by its own offset or in the upload timezone, falls
  outside the years 1 to 9999 is rejected (`timestamp_format_invalid`), so
  `0001-01-01T00:00:00+01:00` refuses rather than failing the job unexplained.
- The accepted timestamp formats are an explicit, enumerated contract rather
  than whatever the underlying date library happens to parse. A bare numeric
  date that could be read day-first or month-first is read only under a format
  the source's stored interpretation declares, as a layout profile's timestamp
  format does ("Profiled table adapter"). Plain CSV reading declares none and
  rejects it with `timestamp_locale_ambiguous` rather than resolving it by a
  guess.
- A rejection under any rule above is a deterministic input failure with a
  specific, user-facing cause naming the offending value and rule. It is not a
  quality flag on an accepted row.
- The timezone provenance persisted with the run and its measurements reflects
  the zone actually used for the conversion. A stored zone that disagrees with
  the interpretation applied is a defect, not a cosmetic mismatch.
- One column may hold naive and offset-aware timestamps together. Every point
  keeps its own UTC instant, and that instant is what every reader uses. The
  channel's `timezone` is the zone its naive timestamps were placed in. A point
  with its own offset does not change it, and a channel whose timestamps all
  carry an offset has no `timezone`. The offset as written stays in the kept
  source file; the channel does not store it.

## Run time origin

Decided 2026-08-30, adopting the 2026-08-29 external audit recommendation.

- For timestamp-derived data, canonical relative time is
  `(ts_utc - run_origin_ts_utc) / 3600`, evaluated against one explicit run
  origin recorded on the run.
- The run origin is never a file-local minimum. A second file, a partial
  re-upload, or a reprocess of a subset must not move the origin, and two files
  belonging to one run must not each be anchored to their own first row.
- The run origin is versioned and auditable: the run records which origin is in
  force, where it came from, and when it was established.
- Upload time, ingestion time, job creation time, and any other pipeline clock
  are never an experiment-time anchor. They may be recorded as operational
  metadata and must not be written into a scientific start, end, or origin
  field.
- A run whose source supplies only relative time and no physical anchor keeps
  `NULL` persisted start and end boundaries. Such a run is relative-only until a
  physical anchor is supplied; the absence is represented, not filled in.
- Changing a run's origin is an atomic, audited rebase: the new origin and every
  derived relative time it affects are rewritten in one transaction, recorded in
  the audit log, and accompanied by **exactly one** `runs.data_revision`
  increment for that run, under the transaction-owner rules of
  `docs/contracts/workspace-writer-inventory.md`. A rebase that partially
  applies, or that increments the revision once per file or per batch, violates
  this contract.

## Value-fidelity oracle

The [value-fidelity oracle](fixtures/value-fidelity/README.md) covers timestamp
interpretation and the `time_hours` origin. For every change to the expectations,
regenerate `expected.json` with the checked-in generator. It runs both CSVs through
the upload endpoint and ingestion worker. Set `TEST_DATABASE_URL` and
`TEST_MIGRATION_DATABASE_URL` explicitly to the same disposable test database.
When a commit changes `expected.json`, its commit message names the contract section
that requires the new expectations. That section belongs to this contract,
[Run data](run-data.md), or [Measurement read/write](measurement-rw.md).

## Raw value text amendment (2026-09-02)

`measurements_raw.value_raw` is the source CSV cell text verbatim after
`utf-8-sig` decoding, with no other transformation. `value_numeric` is parsed
from that source cell text. This supersedes the pandas-formatted text that the
value-fidelity fixture pinned on 2026-09-02.

## Raw time text amendment (2026-09-03)

`measurements_raw.time_raw` is the source CSV time cell text verbatim after
`utf-8-sig` decoding, for a `Time (h)` column and for a timestamp column alike,
with no other transformation. For a `Time (h)` column, `time_hours` is parsed
from that source text, as `value_numeric` is parsed from `value_raw`. This
supersedes the pandas-formatted text (`0` stored as `0.0`) that the parser wrote
before, and the value-fidelity fixture pins `time_raw` on every raw row from
this date.

## Raw workbook text

A workbook cell read under a layout profile (`layout-profiles.md`, "Workbook
container") has no text as written when it is typed, so its `value_raw` and
`time_raw` are:

- For a number, the shortest decimal that reads back as the stored double
  (Python's `repr`) with a trailing `.0` dropped: `3`, `0.1`, `1e-05`.
- For a date, a date and time, or a time of day, ISO 8601 with no offset:
  `2026-03-01`, `2026-03-01T08:00:00`, `00:30:00`. It is the wall time the
  workbook stores, placed by the interpretation's time zone.
- For a duration, an ISO 8601 duration in hours, minutes and seconds:
  `PT36H30M0S`.

A text cell keeps its text, as a delimited cell does. `value_numeric`, `ts_utc`
and `time_hours` come from the typed value, not from this text. A typed cell in
a tag, unit, identifier or series key column reads as the same text, a boolean
as `TRUE` or `FALSE`.

## Plain CSV reading

The plain time-series CSV parser, `fermplot_csv_v3`, reads all selected columns or refuses the file.
It never drops a cell it cannot read and ingests the rest. A refusal stages no row and
fails the job under the rule's code, naming the row, column and cell text
(`ingestion-worker.md`, "Rejected parse values").

- The file is comma-separated UTF-8, with or without a byte-order mark. A line that
  splits into more fields than the header is `csv_parse_invalid`, and so is a file
  that does not tokenize or that holds a NUL byte.
- A header `Time (h)` names elapsed hours and a header `Timestamp` names an instant,
  in any case and with surrounding whitespace. A header with no such column is
  `csv_time_column_missing`, and the detail lists the headers it found.
- Each other column belongs to the nearest time column on its left. A column holding
  any non-blank cell with no time column on its left is `csv_column_before_time`; an
  entirely blank column is ignored.
- A value cell reads under the numeric cell rule (`ingestion-worker.md`,
  "Numeric cells"). A missing cell carries no reading; a cell that is not a number is
  `value_not_numeric`, and a non-finite one `non_finite_value`.
- A `Time (h)` cell is a plain decimal number of hours. A cell that is not one,
  including `HH:MM:SS` and a units row's `h`, is `time_not_numeric`. A `Timestamp`
  cell reads under "Timestamp interpretation" above.
- A reading whose time cell is missing is `time_missing`. A row whose time and value
  cells are all missing is blank and carries nothing.
- Down a `Time (h)` column, a time earlier than the last non-missing time above it is
  `clock_restart`, and the detail names both rows. A repeated time is not a restart.
- A file that holds no reading at all is `no_rows_parsed`.

The synthetic corpus loader is the only writer of `excluded_columns` in plain CSV
`interpretation_options`. It stores the sorted list of source headers transferred to the
separate assay upload. The plain time-series parser skips those headers on ingestion and
reprocessing while retaining the original file. When the key is absent, the parser excludes
no columns under this option.

A source recorded as `fermplot_csv_v2` read the same cells but dropped a cell it could
not read. No parser implements it now, so such a source answers
`source_interpretation_unsupported` on reprocess.

## Assay CSV header amendment (2026-09-03)

Assay CSV headers are interpreted positionally before any row dictionary is
built. Each header has a source-facing name with a leading byte-order mark and
surrounding whitespace removed, plus a case-folded field name used to match the
required assay schema. The source-facing spelling and case are retained in
ingestion metadata.

An empty source-facing name is rejected with `assay_header_empty`. Two headers
that resolve to the same case-folded field name are rejected with
`assay_header_duplicate`, including names that differ only by case, surrounding
whitespace, or a byte-order mark. The duplicate rejection names the normalized
field and both one-based source column positions. These header failures occur
before row validation, and row-width validation uses the physical header count.

The optional `aliquot` and `injection` columns supply trimmed, case-sensitive labels
of up to 255 characters. The optional `repeat` column supplies a positive integer,
stored as `repeat_ordinal`. Blank cells leave the corresponding field unset. Rows for
one sample and analyte can coexist when their aliquot, injection, or repeat values
differ. When those fields match, including blanks, `assay_duplicate_result` names both
rows, their shared sample and analyte, and the values of the repeat fields the file
declares. Different methods, preparations, or reported values alone do not distinguish
rows. A samples layout profile reads these same fields
through its `aliquot`, `injection`, and `repeat` roles.

Time-series and assay ingestion read the retained file once, through one reader, and
parse the bytes of that read. The reader compares their SHA-256 with
`data_sources.checksum` before any parser sees them; a first ingestion and every
reprocess take this path. A mismatch fails the job with `source_checksum_mismatch`,
which names the data source and the expected and actual digests, and publishes no
generation. A file that cannot be read fails with `source_read_failed`. A source with
no stored checksum is read unchecked. Assay summary metadata, including the
source-facing columns, is derived from that parse and does not reopen the source.

A plain assay CSV whose stored parser version or timestamp policy this runtime does
not implement is `source_interpretation_unsupported` before any row is read, whichever
time columns it states. The refusal names the stored `parser_version` and
`timestamp_policy`.

## Run-origin delivery amendment (2026-09-03)

This amendment delivers the run-time-origin decision above with the following
concrete persistence and transition rules.

- `runs.origin_ts_utc` is the optional absolute origin and
  `runs.origin_kind` is `declared` or `derived`; the two fields are co-null.
- Every point of a channel row (`measurement_channels`) that carries `ts_utc`
  stores `time_hours = (ts_utc - origin_ts_utc) / 3600`. A derived origin is the
  earliest timestamp candidate ever observed across the run's timestamp-shaped
  sources. A later source keeps it; an earlier source advances it backward and
  rebases the channel rows, with their first and last hours and last value, in
  one transaction. The raw, normalized and curated rows keep the hours their
  generation wrote and are not rebased.
- An operator declares an origin with `PATCH /api/runs/{run_id}` and
  `origin_ts_utc`. The server records `origin_kind = declared`, rebases all
  timestamp-shaped channel rows, audits the run update, and increments
  `data_revision` once. A timestamp candidate never replaces a declared origin.
  Clearing a declared origin is not supported.
- A source containing only `Time (h)` keeps those values verbatim and stores
  `data_sources.origin_provenance = relative_frame`. Those rows never select and
  never move a run origin, and their `time_hours` are never rebased.
- A `declared` origin is the physical anchor this contract's run-time-origin
  section allows, so when a run has one, the points of its `relative_frame`
  sources are projected onto it: the instant of a point is
  `origin_ts_utc + time_hours`. A projected instant is derived from the origin
  rather than read from the file, so it is not stored: the channel row records
  `time_source = 'projected'` with NULL `ts_utc`, set-based, on declaration and
  at every publication, and every reader derives the instant from the run
  origin. A later declared origin therefore moves the instants without a
  rewrite. Under a `derived` origin, or none, those points have no instant.
  `timezone` still describes how the file's own time was read, and a relative
  frame supplies none.
- Process phases and samples carry both an absolute instant and elapsed hours,
  and the elapsed value is what readers plot. On a run with an origin, a sample
  or phase bound that has an absolute instant stores the hours of that instant.
  `POST /api/runs/{run_id}/samples`, `POST /api/runs/{run_id}/phases` and, for
  each bound it sends, `PUT /api/runs/{run_id}/phases/{phase_id}` derive them
  from the instant and refuse supplied hours more than 1e-3 h away with
  `422 {"code": "elapsed_hours_disagree", "field", "supplied_hours",
  "derived_hours", "message"}`, writing nothing. A phase whose derived and
  supplied relative bounds run backwards is `422 invalid_process_phase`. On a
  run without an origin both values are stored as supplied. Assay ingestion
  follows the same rule for a new sample, whose rows may give the hours and the
  `sample_timestamp` together or on different rows, and for an existing sample
  whose hours or timestamp the file fills: the sample stores the hours of its
  timestamp. On a declared origin, hours more than 1e-3 h from them refuse the
  file with `time_inconsistent`, storing no sample or result. On a derived
  origin the file's hours are not compared, so the outcome does not depend on
  whether a time-series file arrived first. A file that gives an existing sample
  its stored timestamp keeps the stored hours without comparing them, so a
  source still reprocesses after a rebase restated them. A file that gives an
  existing sample a different timestamp is `assay_sample_metadata_conflict`.
  The refusal's context names the sample's first `row`, the `sample_code`, the
  hours (`column` `sample_time_hours`, `value`), the `sample_timestamp` and the
  `timestamp_hours` of that timestamp after the origin.
  A rebase restates the hours of every phase and sample that has an absolute
  instant. A phase or sample with only relative hours is already in the run's
  frame and is left alone.
- A run without an origin has NULL `run_start_ts_utc` and
  `run_end_ts_utc`. Upload and ingestion clocks have no path into those fields.
  A run with an origin uses that same instant as its persisted start boundary;
  its end is the latest absolute measurement timestamp, or the origin when no
  absolute measurement exists.
- Initial ingestion and reprocess both read the persisted origin before parsing.
  Parsing is read-only with respect to the run: new rows get their `time_hours`
  against `min(persisted origin, this file's earliest timestamp)` and nothing is
  written to the run. The origin advances, and existing rows are rebased, only in
  the publication step, after the new generation is canonical and only on the
  success path, so an attempt that ends up failed leaves the origin, every
  `time_hours` and `data_revision` exactly as it found them. Parsing holds no
  lock on the run, so publication takes the run row lock and compares the origin
  the parse read, its instant and its kind, with the run's origin. When they
  differ, because an operator declared an origin or another source's publication
  moved a derived one during the parse, the attempt fails with
  `run_origin_changed`. An ingestion job retries it and the next attempt parses
  against the current origin; a remap or reprocess that meets it fails and is
  started again. In the job's parse step, `origin_ts_utc` is the
  origin the generation's hours are measured from, and publication does not
  overwrite it; `origin_rebased` records whether this attempt moved the run's
  origin, `origin_rows_rebased` is the number of points, process phases and
  samples the rebase restated, and `relative_rows_projected` is the number of
  points whose channel row the publication marked as projected.
  Publication remains the transaction owner and increments the run revision
  exactly once for the whole scientific mutation.
- The `0011_run_origin` revision performs the one-time transition. Runs whose
  absolute times appear only on curated rows are corpus runs placed by their
  manifest and take `origin_kind = declared`; runs with timestamp rows and no
  `run_start_ts_utc` are initialized at `min(ts_utc) - min(time_hours)`; every
  run it touches has its boundaries restated and its `data_revision` incremented
  once. The downgrade drops the columns and restores nothing.

## Declared clock alignment

A clock alignment is a person's statement about one data source: the zero of this
source's elapsed time is the run's zero. Its only kind is `run_zero`; it carries no
offset. It is declared with `PUT /api/data-sources/{data_source_id}/clock-alignment`
and body `{"kind": "run_zero"}` and withdrawn with `DELETE` on the same path. Both
take a technician and an `Idempotency-Key`, return the run command receipt, audit the
data source and increment the run's `data_revision` once. The request names the source
and not the alignment, so a late retry without the key could undo a later withdrawal or
declaration (`conventions.md`, "Idempotency keys"). Declaring an aligned source or
withdrawing from an unaligned one changes nothing, writes no audit row and leaves the
first declaration's person and time in place.

- Only a source with `origin_provenance = relative_frame` can be aligned. A
  declaration on any other source is `422 clock_alignment_requires_relative_frame`,
  and the database refuses both an alignment row for such a source and a move of an
  aligned source out of `relative_frame`.
- `source_clock_alignments` holds at most one row per data source, with the
  declaring principal, its name at the time and the transaction time. The row's
  workspace and run are the source's, enforced by a composite foreign key, and the
  row is deleted with its source.
- The alignment is read with `GET /api/runs/{run_id}/data-sources`, a viewer read that
  lists the run's sources oldest first in the offset form. Each source carries its
  `origin_provenance`, which says whether it can be aligned, `clock_alignment`, null
  or `{kind, actor_name, declared_at}`, and `source_profile`, the profile and revision
  it is read under (`source-profiles.md`, "Uploads"). A run outside the active workspace
  is a generic `404`.
- The alignment is consumed only by physical-window resolution
  (`docs/contracts/scientific-specifications.md`, "Physical window frame
  amendment"). Plots, exports, run-data series and the projection of
  `relative_frame` rows onto a declared origin keep the rules above: an alignment
  writes no `ts_utc`, moves no `time_hours`, never selects or moves a run origin, and
  a `derived` origin still projects nothing.

## Duplicate timestamp amendment (2026-09-04)

Two rows that report one metric at one point in time were legal and undefined.
This section decides what they mean, and the decision differs by what the source
file uses for time.

For a timestamp-shaped source, two rows that report one metric column at one
instant, after strict parsing to `ts_utc`, are a deterministic input failure. An
instrument cannot hold two values at one instant, so a repeat is an export
defect. The rejection code is `duplicate_timestamp`; it names the metric column,
the instant, and both source row indexes, and it happens at parse time before any
row is staged, like the DST-gap and locale rejections above. No collapse rule —
last wins, first wins, mean — is applied; none of them can tell which observation
was real.

Two differently spelled columns that resolve to one metric at one instant are the
same failure under the same code, rejected once metric resolution has run and
naming the metric, the instant, and both source columns; the guarantee is about
the metric, not about the spelling a file happened to use.

For a `Time (h)` source, two rows that report one metric at one `time_hours` are
both persisted, while a time earlier than the one above it refuses the file
(`clock_restart`, "Plain CSV reading"). Operators do log a repeated manual reading, and the second one is
an observation, not a defect. Both rows carry a `duplicate_timestamp` validation
flag with `warn` severity and therefore `quality = suspect`. The flag is not a
configurable quality rule: a metric's rule configuration cannot switch it off.
Code that derives a rate, an integral, or a yield must state its own policy for
such a pair rather than silently picking one.

The timestamp-shaped guarantee is held by the database, not by convention: the
partial unique index `uq_measurements_generation_metric_instant` on curated
measurements covers `(ingestion_job_id, measurement_type_id, ts_utc)` where
`ts_utc IS NOT NULL`. Relative rows carry no instant and are outside it by
design. Rows predating generation lineage carry a NULL `ingestion_job_id` and are
outside it too, because NULLs are distinct in a unique index.

## Comparison series frame amendment (2026-09-04)

The value-fidelity oracle's comparison block pins `frame` and
`anchor_event_type` on every series. Both are additive response fields decided by
"Delivered single-frame alignment (2026-09-04)" in
`docs/contracts/run-comparison.md`, and this amendment authorizes the changed
expectation for `docs/contracts/fixtures/value-fidelity/expected.json`. Neither
upload requests an anchor, so both read `frame: run_relative` with no
`anchor_event_type`; every observed value, count, unit and flag the oracle pinned
before is unchanged.

The same comparison block records `source_time_hours` for every retained
observation. In these unanchored fixtures it equals the stored `times` column.
Their comparison-level `event_alignment` is null.

## Channel units

[Unit resolution](metric-identity.md#unit-resolution) defines how ingestion resolves
the file's unit text. When normalization uses a
[profile metric rule](metric-identity.md#channel-rules), a conflicting unit refuses
the file with `layout_unit_conflict`. When ingestion accepts a file, unresolved or
incompatible units can produce a
[`unit_unresolved` warning](run-data.md#warnings).
The affected readings stay out of curated data.

## Acquisition identity

A source channel records an acquisition before normalization. Distinct parser
columns and distinct sources create distinct acquisitions by default, even when
metric resolution assigns the same metric. Sharing an acquisition requires an
explicit segment mapping and an exact declaration of its native coordinate
origin; matching metric names, timestamps, sample codes, or run membership never
supply that declaration. No automatic offset, rebase, or concatenation occurs.

The duplicate-instant rule above applies within one acquisition and metric.
Independent acquisitions may retain observations of the same metric at the same
instant. The curated partial unique index is therefore
`uq_measurements_generation_acquisition_metric_instant`, covering
`(ingestion_job_id, acquisition_id, measurement_type_id, ts_utc)` where
`ts_utc IS NOT NULL`. Duplicate relative coordinates remain real observations and
receive the existing warning within their acquisition. Quality rules evaluate
one acquisition, metric, unit, and native time frame at a time.

An acquisition records its run, workspace, source kind, native coordinate frame,
and optional explicitly supplied instrument, channel, and technical replicate
labels. A segment records the immutable source interpretation and parser channel;
new parser output also supplies the actual column and time-column positions.
A segment always supplies one whole channel: the database refuses a segment whose
`segment_metadata` kind is not `whole_channel` (`chk_acquisition_segments_metadata`).
Backfill does not guess positions or labels. Absolute instants use `absolute_utc`;
relative channels use `source_relative` with the originating source identity.
Assay imports use `sample_collection`, which does not invent an assay timestamp.
New manual assay entries on a run share an acquisition for each metric and method. Its
`manual_entry` native origin holds an `assay_set` with the metric ID and normalized
method. Each result still records its own `manual_entry` observation origin with its entry
ID. Historical manual entries retain their individual acquisitions. Manual entries have
no source or segment.

Raw, normalized, curated, and assay rows retain acquisition and segment identity.
Source-cell origins retain source ID, parser row index, and parser column token.
Long-assay origins use the source, sample, metric, and any supplied aliquot, injection,
or repeat ordinal. A physical
sample and its source-specific `SampleImport` occurrences remain separate from
an assay acquisition. An explicit curated-measurement projection identifies the
same observation and must preserve its acquisition and origin. Any other assay
result with an acquisition sits on an assay acquisition, through an
`assay_results` segment of its own assay source when a source wrote it; the
database refuses a result on a time-series acquisition or segment.

Historical channels are backfilled only when retained source coordinates prove
a consistent native frame. Unproven rows keep NULL acquisition identity and must
be treated as unresolved, never as one shared stream. `legacy_proven` describes
this identity evidence; it does not approve the units, catalogue mapping, quality,
or analytical use of a retained value. Existing values and curation records are
preserved. Correction replay keeps source coordinates as its primary identity;
its secondary metric/time match includes acquisition for new records, while a
legacy secondary match succeeds only when exactly one observation is eligible.

## Duplicate relative order amendment (2026-10-11)

Rows that report one metric at one `time_hours` in one acquisition are returned
in source row order by the run-data and comparison read paths. The order is
taken from the source cell's data source and parser row index, so it is the
same after every reprocess of the file. `relative.csv` in the value-fidelity
oracle carries a same-time pair with different values and `expected.json` pins
their order. The `duplicate_timestamp` validation flag stores only `row_count`;
the row's own `time_hours` is the time it refers to.

## Projected instant amendment (2026-10-11)

A declared origin projects `origin + time_hours` onto the rows of a `Time (h)`
source and records them with `time_source = 'projected'`. A projected instant is
derived from the origin, not reported by the source, so the duplicate rule for
relative sources governs it: two readings at one `time_hours` stay two
observations, both flagged `duplicate_timestamp`, whether the origin was declared
before the upload, after it, or redeclared later, and through every reprocess.

The curated partial unique index
`uq_measurements_generation_acquisition_metric_instant` therefore covers
`(ingestion_job_id, acquisition_id, measurement_type_id, ts_utc)` where
`ts_utc IS NOT NULL AND time_source IS DISTINCT FROM 'projected'`. An instant a
source reported stays database-enforced: it is rejected at parse time as
`duplicate_timestamp`, and the index refuses any curated write that repeats it
within one generation, acquisition and metric.

## Reinterpreted upload amendment (2026-10-15)

A source's interpretation is immutable, and publishing a generation replaces only
that source's earlier generations. An upload to an existing run is therefore
refused with `409 source_interpretation_conflict` when the run already has an
active source with the same checksum and a different interpretation fingerprint.
The detail carries `data_source_id`, the existing source. A source is active
unless every ingestion job it has ended `failed` or `dead_letter`; a source with
no jobs, as the corpus loader writes, is active. The
check runs under a row lock on the run, so two concurrent uploads of one file
under two interpretations cannot both create a source. The same bytes under the
same fingerprint keep the duplicate response. Re-importing a published run under
a changed interpretation needs a source supersession operation, which does not
exist yet.

## AMBR station adapter amendment (2026-10-15)

A second parser family reads ambr250 station exports. Its interpretation is
`source_kind = timeseries`, `parser_version = ambr250_pegasus003_v1` and
`timestamp_policy = ambr_naive_iso8601_100ns_v1`. The upload is one ZIP holding
`VariableIdentifiers.txt` (the channel catalog, Format Version 2.0),
`ambr250 Experiment.txt` and the selected `*.all.csv` history members
(`PEGASUS_TIMESERIES_FILE_003`) of one station. Every history member in the ZIP
must name the same ObjectKey; other members are ignored. A member is identified
by the VariableKey on its third line, never by its file name.

**Clock.** History timestamps are naive. The import has no default zone and
refuses a missing one with `ambr_timezone_required`. UTC is the proposed zone
for this format: the naive stamps fall inside the nonexistent Los Angeles DST
hour, and the export's embedded `DateTimeAppliedAtUTC` fields are UTC. The
strict rules of "Timestamp interpretation" apply unchanged: a nonexistent or
ambiguous local time in the declared zone is refused.

**Interpretation identity.** `data_sources.interpretation_options` holds the
options as canonical JSON (sorted keys, no whitespace, non-ASCII kept), and the
interpretation fingerprint covers them. The options are `adapter_version`,
`station` (the ObjectKey), `channels` (sorted VariableKeys, no repeats),
`interval`, `members` (each selected history member's path, SHA-256,
VariableKey, NAME, UNITS, ROLE, MODE and DATATYPE, sorted by path) and
`member_manifest_digest`, the SHA-256 over the sorted, length-delimited
`(member path, member SHA-256)` pairs of the catalog, the experiment file and
the selected history members. A source without options, every CSV source among
them, keeps the fingerprint it had. A changed option is a different
interpretation: the same ZIP with the same options takes the duplicate
response, and the same ZIP on the same run with other options is refused with
`409 source_interpretation_conflict` under "Reinterpreted upload amendment".
At parse time the adapter derives the options from the stored ZIP again and
refuses any difference from the stored text with
`ambr_member_manifest_mismatch`.

**Channels.** A channel's `column_name` is `ambr1:` followed by the SHA-256 hex
of the length-delimited `(adapter_version, member path, ObjectKey, VariableKey)`,
each part its UTF-8 byte length as 8 bytes big-endian followed by the bytes. The
member's descriptor from the options is stored on its acquisition segment as
`segment_metadata.channel_descriptor`. A token that already names a segment of
the source with another descriptor is refused with `channel_token_collision`.
Metric resolution reads the VariableKey, `unit_raw` is the catalog UNITS kept as
every reader keeps a stated unit (trimmed, then cut to 50 characters;
`metric-identity.md`), and `variable_display_name` is the VariableKey.

**Eligibility.** A requested VariableKey is imported only when its catalog
definition is single, ROLE is `PresentValue` without the `No present value`
flag, DATATYPE is `double` or `int`, MODE is `Continuous` or `Discontinuous`,
UNITS is not blank, and the ZIP holds a history member for it. Catalog blocks
of one KEY that differ only outside NAME, UNITS, MODE, DATATYPE, ROLE and the
bare flag lines are one definition. Each refused key is reported in
`refused_channels` with its code, and the first one's code is the response code:
`ambr_channel_definition_conflict`, `ambr_channel_not_in_catalog`,
`ambr_channel_property`, `ambr_channel_setpoint` (any ROLE containing
`Setpoint`), `ambr_channel_not_present_value`, `ambr_channel_text_payload`,
`ambr_channel_not_numeric`, `ambr_channel_extend_points_forward`,
`ambr_channel_mode_unsupported`, `ambr_channel_unitless` or
`ambr_channel_not_in_package`. A repeated key is `ambr_channel_duplicate` and
an empty list is `ambr_no_channels`. Without a channel list the import takes
the eligible keys, present in the ZIP, of 18 core channels: `pH (pH)`,
`Temperature (°C)`, `DO (% air sat.)`, `OUR (mmol/L/h)`, `CER (mmol/L/h)`,
`Off-gas O₂% (%)`, `Off-gas CO₂% (%)`, `Stir speed (rpm)`, `Air flow (mL/min)`,
`Total gas flow (mL/min)`, `Volume - net water loss (mL)`,
`Base volume pumped (mL)`, `Acid volume pumped (mL)`,
`Antifoam volume pumped (mL)` and `Feed#1` to `Feed#4 volume pumped (mL)`. When
none of them qualifies the import is refused with `ambr_no_channels`.

**Time.** A history timestamp is `YYYY-MM-DDTHH:MM:SS.fffffff` with seven
fractional ASCII digits; any other text is `timestamp_format_invalid`.
`time_raw` keeps the token, and `ts_utc` is the token floored to the microsecond
and localized in the declared zone. Two different tokens in one channel with one
microsecond floor are refused with `ambr_submicrosecond_collision`, naming the
channel, both record indexes and both tokens. The same token twice in one
channel is `duplicate_timestamp` under "Duplicate timestamp amendment".

**Interval.** The optional `interval` is a half-open `[start, end)` of naive
times in the declared clock with up to seven fractional digits, stored with
exactly seven. Each record's token is compared with it exactly on 100 ns
ticks, using all seven digits. Records outside it are not imported and are
counted per channel as `interval_excluded` in the parse step's variable summary.
A malformed bound, or a start that is not before the end, is
`ambr_interval_invalid`. The collision and
duplicate rules apply to the records inside the interval.

**Values.** A value is a plain ASCII decimal number, with optional sign and
exponent, that parses finite, and is stored as `value_numeric` with
`value_condition = finite`. `NaN`, `Infinity`, `-Infinity` and the empty token
are stored with no numeric value and the conditions `nan`, `pos_inf`, `neg_inf`
and `blank`. Any other token refuses the whole import with `ambr_value_invalid`;
the adapter never stores a row as `invalid_lexical`. A third field on a record
is kept as `raw_metadata.annotation`.

**Intake bounds.** The upload is at most 50 MiB compressed. The ZIP holds at
most 1,024 members, and their declared uncompressed sizes sum to at most
128 MiB; the bytes read across distinct members are held to the same 128 MiB.
Past either bound the import is refused with `ambr_zip_too_many_members` or
`ambr_zip_too_large`. The catalog is at most 8 MiB. A catalog or history line is
at most 4,096 bytes, refused with `ambr_catalog_invalid` or
`ambr_record_invalid`. One import emits at most 2,000,000 records after the
interval is applied, refused with `ambr_too_many_records`. Member paths that are
absolute, contain `..` or a backslash, repeat, are symbolic links or are
encrypted are refused with their own `ambr_zip_member_*` code.

## Profiled table adapter

A new time-series upload with a grammar 1 profile (`docs/contracts/layout-profiles.md`)
stores `source_kind = timeseries`, `parser_version = fermplot_table_v2` and
`timestamp_policy = declared_format_v1`.

**Admission.** A `timeseries` upload carries the profile in its `layout_profile` form
field, at most 512 KiB of UTF-8, validated before anything is stored. A field that is
too long or is not a profile, or a profile whose `target` the `file_kind` does not take
(`timeseries` takes a `timeseries` profile, `assay` a `samples` one, "Profiled samples
adapter"), is refused with `422 layout_profile_invalid`; a grammar failure's detail
carries its `problems`, and a mismatch's its `target` and `file_kind`.

The profile's container decides the names the route takes:

- A `delimited` profile takes `.csv`, `.tsv` and `.txt` names with the plain CSV media
  types plus `text/tab-separated-values`.
- A `workbook` profile takes an `.xlsx` name whose bytes open as a ZIP archive, else
  `415`. The reader's bounds apply from there (`layout-profiles.md`, "Workbook
  container").
- Any other name under a profile is refused with `422 layout_container_mismatch`. Its
  detail carries the `container` and the `extensions` it takes.

Without a profile the route takes `.csv` only, and refuses an `.xlsx` name with `422
layout_workbook_profile_required`. A `timeseries` or `assay` upload named `.xls`,
`.xlsm` or `.xlsb` is refused by name, with or without a profile, with `422
layout_workbook_format_unsupported`, whose detail carries the `extension`. `GET
/api/upload/limits` reports every profiled name as `layout_profile_extensions`, the
delimited media types as `layout_profile_media_types`, and `layout_profile_max_bytes`.

**Interpretation identity.** `interpretation_options` holds the profile's
`canonical_json` (`layout-profiles.md`, "Grammar version 1"), and the fingerprint covers
it, so a profile that differs in any field is a different interpretation. The same bytes
under the same interpretation take the duplicate response. On the same run, a different
interpretation is refused with `409 source_interpretation_conflict` under "Reinterpreted
upload amendment". A split (`retained-scientific-inputs.md`, "Splitting a staged file into
runs") makes one upload several sources, each holding the profile with `series.select`
set to its own label, so each is its own interpretation, and a run with an active source
of one series refuses another series of the same file as a reinterpretation. The interpretation timezone, the upload's `timezone`, places naive
timestamps, and the rules of "Timestamp interpretation" apply to every timestamp the
declared format reads.

**Layout fingerprint.** A third key stands beside the file checksum (which bytes) and the
interpretation fingerprint (which choices were applied): the layout fingerprint says
which layout the table has (`layout-profiles.md`, "Layout fingerprint"). Each ingestion
stores the signature and the fingerprint of the table the executor found on the data
source (`layout_signature`, `layout_fingerprint`, set together). Only this adapter sets
them; a source read by any other parser keeps both null, and so does a source not
ingested since they were added. Two files of one layout read under one profile have two
checksums, one interpretation fingerprint and one layout fingerprint. The layout
fingerprint decides nothing at ingestion: the duplicate rule keys on the checksum and
the interpretation fingerprint, and a source profile match only lists profiles for a
person (`source-profiles.md`, "Matching a file to a profile").

**Reading.** The ingestion worker parses the stored options and executes them over
the stored bytes, and reprocess reads the same stored interpretation. Stored options
that no longer parse as a profile are `source_interpretation_unsupported`. A
channel's `column_name` is its header text, or in a long table its tag, and its
`channel_descriptor` (`header`, `tag`, `unit`) is stored on its acquisition segment.
Metric resolution reads the `column_name` as a plain CSV header resolves, and
`variable_display_name` is the `column_name`. A series read names a mapped channel by
its metric's catalog name and an unmapped one by that `column_name`; each point's
observation origin keeps the `column_name`. A channel's unit is its records'
`unit_raw`, read from the place the profile declares.

A source stored under `fermplot_table_v1` skips missing markers on reprocess.
Version 2 stores non-blank markers as unavailable readings. The parser version is
part of the interpretation fingerprint, so uploading the same bytes with the same
profile on a run whose v1 source is active returns `409 source_interpretation_conflict`.

**Refusals.** The executor's refusals are listed in `layout-profiles.md`. Before
storing, the adapter also refuses a record its storage cannot hold: a channel name over
255 characters, a time cell over 100 or a value cell over 500 is
`layout_bound_exceeded` with `bound` `channel_chars`, `time_chars` or `value_chars`
at that cell. A wide table's channel name is its header cell, so that refusal names the
header row; a long table's is its tag cell. A long-table channel whose unit changes
between two of its readings, a blank unit among them, is `layout_unit_changed`, naming
the channel and the row of its first reading. A row with no reading has no unit to
compare.
Each refusal fails the job on its first attempt, and its safe message names the row,
the column and the value.

## Profiled samples adapter

An assay source whose stored interpretation holds a grammar 1 profile with `target`
`samples` is read under `source_kind = assay`, `parser_version =
fermplot_samples_table_v2` and `timestamp_policy = declared_format_v1`. Admission, the
accepted names and media types, and interpretation identity are those of the profiled
table adapter: `interpretation_options` holds the profile's `canonical_json`, and the
interpretation timezone places naive sample times under "Timestamp interpretation".

**Reading.** The assay step verifies the stored checksum, then reads the stored bytes
under the stored profile (`layout-profiles.md`, "Samples"); reprocess reads the same
stored interpretation. Stored options that no longer parse, or whose `target` is not
`samples`, are `source_interpretation_unsupported`. The rows then take the plain assay
path: duplicate repeat identities are `assay_duplicate_result`, a sample whose fields
disagree across its rows is refused, and each analyte must name a catalogue metric
(`unknown_analyte`) and each unit a catalog unit (`unknown_unit`). A rejected reported or
canonical unit, or a reported unit that cannot convert through the unit tree or metric's species,
produces `assay_unit_incompatible` (`metric-identity.md`). A result's `metadata` holds its `source_row_number` and its
`source_field`, the header text of its column. The summary's source columns are
`header.find`. An analyte cell that states a reporting bound, such as `<0.1`, stores the
bound in the cell's unit and its `censoring` (`metric-identity.md`).

A source stored under `fermplot_samples_table_v1` reprocesses as it was first read: an
analyte cell holds only a number, so `<0.1` is `value_not_numeric`. The parser version is
part of the interpretation fingerprint, so the same bytes under the same profile on a run
whose v1 source is active are `409 source_interpretation_conflict`.

**Refusals.** The executor's refusals are listed in `layout-profiles.md`. Each fails
the job on its first attempt, and its safe message names the row, the column and the
value.

## Cedex Bio HT reader

An `assay` upload whose `assay_reader` form field is a JSON object of at most 64 KiB,
`{"reader": "cedex_bio_ht", "analytes": {test code: metric code or null}}`, is read
as a Roche Cedex Bio HT result export under `source_kind = assay`, `parser_version =
fermplot_cedex_bio_ht_v2` and `timestamp_policy = strict_iso8601_v1`. Nothing reads
the file to choose this reader. The route takes a `.txt` file whose MIME type is CSV
or plain text. `assay_reader` sent with another `file_kind` or with a `layout_profile`,
or one that does not validate (an unknown key, an unknown reader, an empty map, a test
code with whitespace or a control character, a metric code with a control character),
is `422 assay_reader_invalid` and creates no data source.
`interpretation_options` holds the object's canonical JSON, so the same bytes with
another analyte map on the same run are `409 source_interpretation_conflict`, and
reprocess reads the stored map.

**Format.** A tab-separated UTF-8 file with no header. Line 1 is the title row: row
type `0`, `#ARC-FILE#`, `1.1a` and `CEDEX BIO HT` in fields 1, 3, 4 and 7, and the
software version in field 9. Every other non-blank line is a result row of type `40`,
one per sample and test, whose fields depend on the version. Version
`5.0.0.1206 (1206.0)` writes 12 fields: row type, measurement time, test code, two
blank fields, sample identifier, sample role, unit, flag, result, an unread number and
`R`. Versions `6.0.0.1905 (1905)` and `7.0.0.2410 (2410)` write 13: row type,
measurement time, sample identifier, batch identifier, sample role, field 6, test code,
dilution, unit, flag, result, an unread number and `R`. Fields past these are empty
padding.

**Reading.** Each result row's test code must be a key of the analyte map. A null value
sets that test's results aside: the row still keeps the format, including its flag,
dilution and field 6, but its measurement time, sample identifier, result and unit are
not read. Any other value is the metric code its results become, which then takes the
plain assay path (`unknown_analyte`, `unknown_unit`, `assay_unit_incompatible`,
`assay_duplicate_result`). A read result keeps:

- the trimmed sample identifier as its sample code; a v6 or v7 file holds one batch
  identifier throughout;
- the result as a number, and the unit the row states, never a default. A result whose
  first character after whitespace is `<` or `≤` is a reporting bound the true value is
  below, and one starting `>` or `≥` a bound it is above: the number after the sign,
  read as any result is, becomes the value with `censoring` `left` or `right`
  (`metric-identity.md`), and converts to the canonical unit as any value does. Only the
  result decides this: a `< TEST RNG` or `> TEST RNG` flag on a plain number leaves it
  uncensored;
- the test code as `method`, a `1/N` dilution as `dilution_factor` N, and a `1/N` field 6
  verbatim as `preparation`. Neither is applied to the value;
- quality `suspect` and a `deviation_note` naming the flag when the row has a flag
  (`< TEST RNG`, `> TEST RNG`, `v`, `c` or `p`), else `good`;
- `metadata.source_row_number`, the physical line, `metadata.source_field` `result`,
  and `metadata.measured_at`, the row's measurement time placed in the interpretation
  timezone under "Timestamp interpretation" and written as ISO 8601 UTC.

A source stored under `fermplot_cedex_bio_ht_v1` reprocesses as it was first read: a
result holds only a number, so `< 10.04` is `value_not_numeric`. The same bytes and
analyte map on a run whose v1 source is active are `409 source_interpretation_conflict`,
because the parser version is part of the interpretation fingerprint.

The file states no draw time, so the reader gives no sample a time: `sample_time_hours`
and `sample_ts_utc` are null on every row. A sample the run already holds keeps its
time and gains the results. A new sample is created untimed, and a later upload that
states its time fills it in. A measurement time is still read, so a naive one with no
interpretation timezone is refused.

**Refusals.** The file is refused whole at the first rule it breaks, each failing the
job on its first attempt with a safe message that names the row, the field and the
value:

- `bio_ht_title_invalid`: line 1 is not a Cedex Bio HT title row.
- `bio_ht_version_unsupported`: the software version is not one of the three above.
- `bio_ht_field_count`: a row has fewer fields than its version writes, or text past them.
- `bio_ht_code_unknown`: a row type other than `40`, a sample role other than `SAM`, a
  last field other than `R`, a v5 blank field that is not blank, or a flag not listed
  above.
- `bio_ht_analyte_unmapped`: a test code the analyte map does not name.
- `bio_ht_unit_missing`: a read result with a blank unit.
- `bio_ht_dilution_invalid`: a dilution or field 6 that is neither blank nor `1/N`.
- `value_not_numeric` or `non_finite_value`: a read result that is neither a finite
  number nor one sign followed by one, such as `<abc`, `<<1`, `<=5` or `~5`; a bound
  `> inf` is `non_finite_value`.
- `layout_sample_code_missing`, `layout_identifier_changed` (a second batch) and
  `layout_bound_exceeded` (a file over 50 MiB, a line over 131,072 characters, a sample
  identifier over 100 characters, or more than 2,000,000 results).
- the `timestamp_*` codes for a measurement time, and `csv_parse_invalid` for a file
  that is not UTF-8 or holds a NUL character.

## Analyser report readers

An `assay` upload whose `assay_reader` names `vi_cell_xr` or `nucleoview` is read as one
cell-counter report: a single sample's results, written one key and value per line. The
form field, its 64 KiB bound, `422 assay_reader_invalid`, the canonical
`interpretation_options`, `409 source_interpretation_conflict` and reprocess follow
"Cedex Bio HT reader". Each key of `analytes` must be a result key of that format, listed
below; any other key does not validate. Nothing reads the file to choose a reader.

| `reader` | `parser_version` | `timestamp_policy` | File |
| --- | --- | --- | --- |
| `vi_cell_xr` | `fermplot_vicell_xr_v2` | `vi_cell_xr_local_time_v1` | `.txt` |
| `nucleoview` | `fermplot_nucleoview_v2` | `nucleoview_offset_time_v1` | `.csv` |

**Every line is accounted for.** The reader skips blank lines and the format's headings
and spacers. Every other line is a key and a value, and its key is one of:

- a format marker, whose value must be the one the reader supports. Markers are checked
  before any value is read, so a report of another format version refuses as such;
- the sample, time or dilution key, which the reader reads;
- a result key, which must be in the analyte map. A null sets the result aside unread;
  a metric code reads the value as that metric, which then takes the plain assay path
  (`unknown_analyte`, `unknown_unit`, `assay_unit_incompatible`, and
  `assay_duplicate_result` for two results mapped to one metric);
- a metadata key the reader does not read. A numeric setting must still be a number.

Any other key, a key stated twice, or a line that is not a key and a value refuses the
file at that line.

**Units.** Each result key states its unit, scale included, and the reader maps it to
exactly one catalogue symbol: Vi-CELL XR's `cells / ml (x 10^6)` is `10^6 cells/mL`.
No value is multiplied, and a percent stays a `%` value. A result key that states no
unit (a count, a circularity) may only be set aside; mapped to a metric it refuses.

**Numbers.** A read value is a plain finite number in `.` decimal notation (`2.45E6`
reads). A read result whose first character after whitespace is `<` or `≤` is a
reporting bound the true value is below, and one starting `>` or `≥` a bound it is
above: the number after the sign, read as any value is, becomes the value with
`censoring` `left` or `right` (`metric-identity.md`), and converts to the canonical unit
as any value does. A NucleoView `Estimated cell diameter [um]` of `<8` is `left` with 8.
A numeric setting or a dilution never states a bound. Neither format documents an empty
marker, so a blank value, `Not determined`, `10.00%`, a sign before anything but a
number (`<abc`, `<<1`, `<=5`), a value carrying a scale or unit such as
`87.4 x10^6 cells/ml`, and a value carrying a note such as
`3.58E3 (Out of optimal range)` all refuse with `value_not_numeric` at their line; a
bound `> inf` is `non_finite_value`. A result set aside is not read.

A source stored under `fermplot_vicell_xr_v1` or `fermplot_nucleoview_v1` reprocesses as
it was first read: a result holds only a number, so `<8` is `value_not_numeric`. The
same bytes and analyte map on a run whose v1 source is active are
`409 source_interpretation_conflict`, because the parser version is part of the
interpretation fingerprint.

**A read result keeps** the trimmed sample value as its sample code, the number and the
unit its key states, the dilution as `dilution_factor` (not applied to the value),
`metadata.source_row_number` (the physical line), `metadata.source_field` (the key) and
`metadata.measured_at`, the measurement time in ISO 8601 UTC. Method and preparation
are null and quality is `good`. A report states no draw time, so the reader gives no
sample a time, with the consequences "Cedex Bio HT reader" lists.

**Vi-CELL XR.** A UTF-8 text report. Line 1 is `Vi-CELL XR 2.06.3`, the only version read.
Other lines are `key : value`, or `key :` with an empty value; `Results:` and
`Settings:` are headings. Each heading appears at most once, `Results:` before
`Settings:`; a repeated or out-of-order heading, such as a second result block,
refuses with `report_line_invalid` at that line.

- Sample: `Sample ID`. Dilution: `Dilution`, a number above 0. `Time` must be blank.
- Measurement time: `RunDate`, a wall time written `29 Sep 2023  5:21:32 AM` (an English
  month, one or two spaces, a 12-hour clock) and placed in the interpretation timezone
  under "Timestamp interpretation", so a report with no declared timezone is refused.
  `LogDate` and `FileDate` must read in the same writing.
- Results with a unit: `Viability (%)` in `%`; `Total cells / ml (x 10^6)` and
  `Total viable cells / ml (x 10^6)` in `10^6 cells/mL`; `Average diameter (microns)` in
  `um`. Results without one: `Images`, `Saved images`, `Total cells`, `Viable cells`,
  `Nonviable cells`, `Average circularity`, `Average cells / image`,
  `Total diameter sum`, `Total circularity sum`, `Background intensity sum`.
- The brightness, diameter, spot-area, circularity, frame, sharpness, cycle,
  internal-dilution, decluster, bin, pixel-ratio, depth and probe-volume settings must be
  numbers. The file name, serial number, user, analysis version, cell type, field of
  view, image size, comment, per-image data arrays and image paths are not read.

**NucleoView.** A NucleoView NC-200 result report, UTF-8 `key;value` lines with an
optional empty third field. Line 1 is the protocol title and a blank value. A line whose
fields are all blank is a spacer. The last non-blank line may be a trailer of `//[`,
eight uppercase hex digits and `]`, whose checksum is not verified. `Instrument type`
must be `NucleoView NC-200` and `csv file version` must be `2`. An NC-202 report and one
whose lines end `;,` are not this format.

- Sample: `Image`, verbatim. Dilution: `Multiplication factor`, a number above 0.
- Measurement time: `Date time`, written `yyyymmdd hhmmss`, at `Time zone offset` whole
  hours from UTC, at most 14 either way. The interpretation timezone is not used.
- Results: `Viability (%)` and `(%) of cells in aggregates with five or more cells` in
  `%`; `Live (cells/ml)`, `Dead (cells/ml)` and `Total (cells/ml)` in `cells/mL`;
  `Estimated cell diameter (um)`, `Estimated cell diameter [um]` and
  `Cell diameter standard deviation (um)` in `um`.
- `Sample Volume (ul)` and `Dilution Volume (ul)` must be numbers. The operator,
  protocol, file name, instrument serial number, login, PC, software, 21 CFR Part 11 and
  event log lines are not read.

**Refusals.** The file is refused whole at the first rule it breaks, each failing the
job on its first attempt with a safe message that names the row, the key and the value,
or the line the file lacks:

- `report_format_unknown`: line 1 is not the format's title, or a format marker is
  missing or names another value.
- `report_line_invalid`: a line that is not a key and a value, including a trailer that
  is not last.
- `report_key_unknown`: a key the format does not have.
- `report_key_repeated`: a key stated a second time.
- `report_key_missing`: no sample line or no time line.
- `report_result_unmapped`: a result key the analyte map does not name.
- `report_unit_missing`: a result without a unit mapped to a metric.
- `report_value_unexpected`: a Vi-CELL XR `Time` that is not blank, a dilution not above
  0, or a NucleoView offset that is not whole hours within 14.
- `value_not_numeric` or `non_finite_value`: a read result that is neither a finite
  number nor one sign followed by one, or a numeric setting or dilution that is not a
  finite number.
- `layout_sample_code_missing` (a blank sample value) and `layout_bound_exceeded` (a file
  over 50 MiB, a line over 131,072 characters, or a sample code over 100 characters).
- `timestamp_format_invalid` for a time not in the format's writing or not a calendar
  date, the other `timestamp_*` codes for placing a Vi-CELL XR `RunDate`, and
  `csv_parse_invalid` for a file that is not UTF-8 or holds a NUL character.
