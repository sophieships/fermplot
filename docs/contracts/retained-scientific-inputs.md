# Retained scientific input storage

Decision date: 2026-09-05. This contract extends the scientific workbench and workspace
ownership contracts. Retained input execution reuses immutable `AnalysisRun` and
`AnalysisResult` history. Scientific writes use the existing responses capability,
which remains disabled by default, and require measured capacity before admission.
There is no implicit workspace allowance or retention expiry for published evidence.

## Shared volume admission

`retained_storage_capacity` identifies the measured upload volume by device number,
retains the operator's measurement digest, and reserves a minimum free-space floor.
`scientific_storage_budgets` separately limits each workspace's new immutable input
bytes. No rows are seeded. Existing sources, database/WAL, backup/restore and operating
headroom must be included in the operator's capacity measurement.

An upload reserves its maximum bytes before opening a writer. A retry of a committed
upload or stage replays its receipt before it reserves (`workspace-writer-inventory.md`,
"Workspace commands"). An upload request UUID is a single admission, never permission
for multiple writers to share a reservation.
Available physical space, less the measured floor and outstanding unwritten reserves,
must cover the new reservation. All writers on the retained volume must participate
before responses can be activated. Legacy upload admission is permitted only when no
capacity is configured and responses are disabled. Once configured, volume protection
continues even when responses are disabled.

A scalar attempt estimates, inside its extraction snapshot and before its first chunk, the
most its chunks can store. Its records take at most 64 KiB, plus 1,536 bytes per
observation and 256 per provenance record, plus six times the PostgreSQL text bytes of what
varies between records (per point, a channel's column name, unit resolution, unit evidence
and unit review; an assay result's proof, method, unit resolution and any retained sample
code; each source, upload, acquisition, mapping and curation row whole). An observation's
fixed fields encode to at most 1,436 bytes and a provenance record's to 203, including each
record's newline. One byte of PostgreSQL text becomes at most six canonical ASCII bytes,
so the estimate covers the records the attempt writes. zlib stores a chunk of `n` bytes of
records in at most
`n + (n >> 12) + (n >> 14) + (n >> 25) + 13` bytes (its `compressBound`), so the estimate
adds that overhead over all the records, with 13 bytes for each of up to 512 chunks, and
the reservation covers even records zlib cannot compress.

The attempt reserves the smaller of the estimate and `RESPONSE_MAX_RETAINED_BYTES`. That
limit must be 1 byte to 2 GiB; any other value fails every attempt with `internal_error`
before it reserves. Only newly written blob bytes are charged, as stored: a chunk that
deduplicates against a stored blob charges nothing. The writer refuses a new blob whose
bytes exceed what remains of the reservation, with `storage_refused` and
`retained_reservation_exhausted`, so an attempt whose estimate exceeds the limit still
publishes when its new bytes fit. The database separately holds one manifest's chunks to
2 GiB.

The accounting transaction takes the volume control before the workspace allowance
and reservation. Admission authority precedes accounting. Domain locks follow it;
job, catalogue and audit locks follow domain locks. Helpers that open an accounting
transaction require a fresh connection or an Engine, never a caller's live transaction.

Committed upload bytes are reflected in physical free space. Release their unwritten
reserve only after durable file and database publication. A failed final bookkeeping
step must never cause deletion of that committed source. Unknown cleanup retains its
charge. A caller may release failed upload reserve only after closing its own writer
and confirming all its paths are absent and unreferenced. Immediate cleanup of that
caller's failed upload is separate from scientific orphan garbage collection.

## File exclusion and immutable evidence

Every source overwrite or deletion and scientific source publication shares a bounded
file lock. The first directory under the upload root is the source lock identity, so
parent or marker cleanup cannot evade the file's exclusion. Whole-volume reset takes
an exclusive volume lock; individual source operations take a shared volume lock
before their source locks, in sorted order. Lock files live beside the upload root so
a root reset cannot unlink its own exclusion. Symlink and traversal paths are rejected.
The private filesystem itself is trusted; this is inter-process coordination between
application writers, not a defense against an administrator replacing lock files.

Published source references pin the original source checksum, uploaded-file path and
retained bytes. Product deletion cannot discard those pins. Development database
rebuild must inspect pins before dropping the database, while holding the whole-volume
exclusion. Disposable isolated test databases and runner-owned temporary directories
remain test artifacts rather than retained product evidence.

Scientific chunks hold at most 4 MiB of records and store at most 4 MiB, and one execution
is at most 2 GiB, 25 million selected observations, 512 chunks and 1,024 retained source
files. These are conservative resource ceilings, not measured host-support claims. Chunks
finalize durably before database references and never overwrite a conflicting digest
target. Failed database publication leaves a charged orphan, never a dangling reference.
No destructive scientific garbage collection is enabled; later collection requires
reference checks, exclusion of publication and active attempts, and the contracted
seven-day grace.

A chunk is written as format version 2: its canonical records, one per line, compressed
with `zlib.compress` at level 6, which writes no timestamp. A chunk whose compressed bytes
would exceed 4 MiB refuses with `retained_chunk_limit`. A blob's `sha256` and
`byte_length` cover the stored bytes. A reader authenticates the stored bytes before
decoding and refuses a chunk with `retained_chunk_size` once it would decompress past
4 MiB. A version 1 chunk stores the records as they are; it stays readable and is never
rewritten. Another zlib build may compress the same records to other bytes, which costs
only deduplication.

## Replay and release evidence

A closed manifest freezes the effective spec, implementation digest, consumed catalogue
and conversion proof, run/acquisition/origin identities, resolved window, ordered input
chunks, source checksums and exclusion accounting. Replay verifies retained file bytes
and executes the pinned method without consulting current observations, conversions or
window coordinates. A different implementation digest refuses replay.

Deployment activation requires an explicit capacity measurement and participation by
all retained-volume writers. Before admitting the first real user, verify recovery of
PostgreSQL and its files from a data-volume snapshot.

## File and database lock order amendment (2026-09-05)

When an operation needs both file and database exclusion, the file exclusion is
outermost: file, live authority, volume capacity/workspace budget/reservation, domain,
job, catalogue, audit. Cleanup and publication must never acquire these in opposite
orders. Upload finish and abandonment acquire their own file exclusion and must be
called after a caller's source-write exclusion has ended. Finish requires the explicit
storage root and validates the full path ancestry before durability/accounting work.

## Multi-file admission and original evidence amendment (2026-09-05)

One upload or corpus entry may retain several artifacts under one reservation.
`finish_retained_upload` accepts the nonempty bounded `retained_paths` tuple, checks and
fsyncs every regular file and containing directory under one exclusion, and compares the
aggregate size with admission. A missing artifact or bookkeeping failure retains the
charge. Abandonment checks both original-upload and synthetic-truth database references
in the two canonical persisted path representations accepted by the shared resolver.

Source pins distinguish `original_upload` from `synthetic_truth`; the latter is the
retained JSON actually consumed by synthetic assay ingestion. Each source has at most
one pin per role and a truth pin requires its original-upload pin. Both count toward the
1,024-file bound. Pins freeze the original database path representation and portable
root-relative key together. The original role protects the source checksum and uploaded
path; the truth role protects the consumed truth path and manifest checksum in upload
metadata. Unrelated upload metadata remains editable. Source/unit eligibility is
unchanged by the existence of a truth file.

Publication prelocks source rows in UUID order, followed by their uploaded-file rows,
before the Run row. This preserves the existing source-before-run curation/reprocess
order. Source-pin triggers only reacquire these already-held locks after the job and
catalogue fences. The manifest's server-assigned, immutable transaction identifier
allows atomic graph construction inside savepoints while refusing later-transaction
attachments. SQL guards also refuse TRUNCATE of retained evidence and history.

The logical file limit does not imply a host can open that many descriptors. Descriptor
exhaustion produces an explicit resource refusal and releases acquired locks; it never
raises host limits. Capacity evidence records the observed descriptor limits as well
as storage/memory/row/byte/time measurements.

## Retained window record amendment (2026-09-06)

The retained window block names the window that was actually applied, for every window
kind the specification allows. `all` records an unbounded window and carries no
coordinates; `interval` records its own ordered native `start_hours` and `end_hours`;
`phase` and `event` record the resolved instance identity, its coordinates and the
alignment evidence consumed to resolve it; `unresolved` records only a reason. A window
record without its bounds is not evidence of an unbounded evaluation, so a bounded
scalar can never be read back as one computed over the whole run. Exclusion accounting
is unchanged and remains the separate count of what the window removed.

## Released software recovery amendment (2026-09-11)

Retain the approved released software images needed to recover their saved scientific
evidence. Identify each retained release by its immutable image digest, with its source
revision and matching deployment configuration. Alpha sends nightly and pre-migration
database dumps to S3. Before admitting the first real user, enable data-volume snapshots
to capture PostgreSQL and the stored files together, with a separately administered copy.
Rehearse recovery with the matching image and verify the retained inputs and replayed
result. See [Data-volume snapshots and recovery](../ops/data-volume-recovery.md).

The running application does not need a general framework for selecting or executing
every historical implementation. An unavailable required image means recovery for that
release is unavailable; a newer image is not silently substituted. Keeping an image or
recording its identifier does not itself establish successful restoration: the release
still needs the applicable restore and replay evidence.

This decision does not change calculation compatibility, result freshness, queued-job
admission, content-checksum verification or the existing replay comparisons. Those rules
remain in force until a separate scientific-versioning decision changes them.

## Live refresh and preserved history amendment (2026-09-12)

The accepted active-response refresh policy recomputes with the current admitted
implementation and compares its scientific output with prior immutable executions.
Every result retains its original build/dependency provenance and authenticated input
evidence. New live pointers do not rewrite old manifests, scalar results, completed
experiment pins or published evidence. Failure or storage refusal preserves the last
successful result and its truthful historical context.

Scientific differences include values, units/conversions, outcomes, selection,
exclusions, windows and origins. Implementation metadata is reported separately;
exact scalar agreement alone is insufficient to establish unchanged evidence.
Current-view refresh does not relax original-byte integrity checks or exact historical
recovery through the required retained release image. No manual per-build scientific
compatibility attestation is required by this policy.

Each new execution records the image tag of the release that computed it (`IMAGE_TAG`)
as `analysis_runs.release`, outside the manifest its root digest covers. It is null
outside a deployed container and is never inferred. History reports it with the runtime
metadata. It takes no part in freshness: two results that differ only in release are
both current. Rows written before the column existed stay null.

Existing capacity reservations, workspace quotas and immutable storage remain the
retention mechanism. This decision authorizes no automatic evidence deletion, cold
storage migration or general historical execution framework. Operational activation
still requires candidate-specific scientific, migration, capacity and restore evidence.

## Retained rates and historical field absence (2026-09-19)

Rate context freezes the consumed `relation` and exact reviewed `approval` in optional
`rate`, alongside the effective spec's input basis, existing unit-chain facts and exact
observation inputs. `RetainedObservation.output_value` remains the evaluator input:
for rate it is the converted basis value before ln. No per-observation slope is stored.
Retained unit records remain unchanged. Replay reads frozen observations, relation,
approval and spec; current catalogue lookup is not a replay dependency. Existing original
byte/digest integrity, implementation/runtime checks and released-image recovery remain.

Rate results carry nonpositive accounting (zero for linear) and fit n, R²/undefined reason
and actual included native bounds. Resolver `log_unit_incompatible` exclusions retain
source/canonical identities and frozen chains alongside full accounting. Scientific
history comparisons include rate relation/basis/approval, consumed chains and fit;
implementation metadata remains separate. Matrix and scientific-query evidence retain
the actual result identity. No second scalar store or preview formula is introduced.

Absent extension fields stay absent when historical specs, plans, units, accounting and
results are reserialized. Historical missing fit evidence means unavailable/not recorded,
never zero n or zero R². No manifest backfill, global exclude-defaults policy or plan-digest
rewrite is permitted. Non-rate context gains no rate block or nonpositive count.

## Retained observations (2026-11-16)

A measured observation is one source cell of one ingestion generation. Its record names
the ingestion job, and its `source_cell` origin names the data source, column and row
index. An assay observation is named by its assay result. No record names a measurement
row; `RetainedObservation` is schema version 2.
For a scalar assay excluded as `result_censored`, the record carries its direction
in `censoring` and its converted `censoring_limit` as a `RetainedNumber`. Replay
uses these records to reconstruct the manifest's directional counts and bounds.

Retained execution reads a run's measured observations from its `measurement_channels`
rows through the channel reader (`services/channel_fetch.py`), after point overrides, and
never from the measurement row tables. Records follow source-cell order: row index, then
column in the database collation, then data source. Every point of a channel row carries
the row's acquisition, ingestion job, metric mapping, metric version, units, unit
resolution and unit evidence, and its unit review is the row's review group whose row
ranges hold it, without the ranges. A channel row always names its acquisition, so a
measured observation is never `acquisition_unresolved`.

`canonical_value` is the point's value after overrides and `normalized_value` the value
ingestion stored, null where the cell held no number. `reported_value` is the value in the
source unit: the row's `source_value` element where `source_unit_id` and `unit_id` are both
set and differ, and otherwise the value ingestion stored, null where the cell held no number
(`measurement-rw.md`, "Source values and the mapping on a channel row").

A channel row whose units differ but whose `source_value` is NULL, or whose unit evidence
names a mapping while its `metric_mapping_id` is NULL, predates the writer of those
columns. A scalar over such a row refuses with `retained_channel_predates_writer`;
reprocessing its source rewrites the row.

A run's channel rows are read whole, so their points are counted first, as the sum of the
rows' `point_count`, and an oversized input refuses before any array is fetched: with
`retained_observation_limit` above the row limit on either path, and on the stored path
with `retained_chunk_limit` above 3,067,392 points, the most that 512 chunks of 4 MiB hold
of a record of 700 bytes. No record is that small, so the count refuses nothing the chunk
ceiling would have admitted.

## Balance input manifests (2026-12-07)

Manifest schema 2 resolves each named balance input independently in one read snapshot.
Each input uses its pinned metric, source kind, assay method, acquisition selector, and
approved unit basis. The context freezes the selected acquisition and resolved window
for each key, including its clock evidence and resolver exclusion counts.
`scientific_manifest_acquisitions` pins each resolved acquisition to the same workspace
and run as its manifest. Observations carry the input key. Assay observations also keep
their sample identity and repeat labels. Co-selected inputs use the same source clock,
the run's origin for timestamped observations, or a declared source alignment. An aligned
relative source shares an absolute clock only with a declared run origin.
Preview takes a slot from the shared interactive preparation allowance. It evaluates
the same retained input evidence as stored preparation without publishing a manifest.

The snapshot also freezes the run facts the evaluator can read. These include the
volume and solution declarations, flattened solution strengths, stated additions with
their kinds, samples and their withdrawals, calibrations, opening context, and operation
mode. The run origin, selected acquisitions, source clock alignments, and volume
generation's sample order and profile revisions are part of the snapshot digest.
The catalogue identities and formulas used during evaluation are retained with them.

Run channels use the same approved catalogue, source eligibility, unit conversion, and
acquisition selection as spec inputs. Their observation chunks and acquisition pins
use the keys `run.volume`, `run.density`, `solutions.<name>`, and `gas.<path>`.
Rebuilt volume can also read `run.evaporation` and a fallback `run.broth_density`.
A run channel with no approval gives `run_fact_metric_unapproved`. One with no eligible
acquisition gives `run_fact_acquisition_none`. An ambiguous selection gives
`run_fact_acquisition_ambiguous`, with the channel key and the first time two eligible
acquisitions both cover, when they overlap. Acquisitions are never combined to construct
a series. Carbon, electron, and mass closures can use the run's retained gas declaration
when the spec leaves gas unspecified. For these closures a run source and an explicit spec
gas declaration give `run_fact_gas_conflict` with both declaration paths.
The snapshot and result retain evaluator accounting for channels the balance reads,
including readings excluded by quality, missing values, and untimed readings.

Replay reconstructs the run facts and evaluator channels from the authenticated snapshot
and observation bytes. It applies the same reactor record builder as prepare. Editing a
declaration, replacing a profile revision, or changing a sample after preparation cannot
change that replay.

The assay method's optional relative `repeat_limit` lives on its pilot metric approval.
The approval omits an unset limit from the bytes it hashes. An assay input averages
injections within aliquots, aliquot means within samples, and sample means at the same
time. A sample keeps its own withdrawal. At each level the relative spread is the range
divided by the absolute mean. A nonzero range at a zero mean exceeds the threshold. An
approval limit withholds above that value and lists the readings. When the limit is unset,
the experiment's pinned conventions supply `repeat_relative_difference`. Preview uses
the current organization conventions for an experiment without a pin. Balance input
resolution requires a convention that supplies the advisory. Above the threshold,
the resolver records the same evidence as an advisory and keeps the mean. The hierarchy,
spread statistic, and advisory threshold are fermPlot conventions.
[FDA, *Investigating Out-of-Specification Test Results for Pharmaceutical Production*,
sections IV.C.1 and V.B.2](https://www.fda.gov/media/158416/download),
[fermPlot decision #72](https://github.com/sophieships/fermplot/issues/72).

Yield admits a left-censored assay for `consumed_concentration`. Substrate net formation
admits it for `concentration`, and both specific uptake methods admit it for `species`
when the calculation declares consumption. The observation carries the reporting limit
in the input basis and its censoring marker. The evaluator uses the endpoints from zero
to the limit to compute bounds. Other censored assays remain `result_censored`.
[ICH M10, section 3.2.4](https://database.ich.org/sites/default/files/M10_Guideline_Step4_2022_0524.pdf),
[reactor balance bounds](reactor-balance.md#substrate-below-the-reporting-limit).

A repeated online time on the selected acquisition withholds the input as
`repeated_time` with the input key and time, even when intake marked both readings
suspect and the quality selection excludes them. A point marked bad during curation
no longer conflicts. The resolver compares instants at microsecond precision, matching
the database's timestamp resolution. [PostgreSQL date and time types](https://www.postgresql.org/docs/16/datatype-datetime.html),
[fermPlot decision #64](https://github.com/sophieships/fermplot/issues/64).

`BALANCE_RESOLVER_VERSION` starts at 1 and hashes `balance_resolver:1` for its
implementation digest. Replay checks this digest and reconstructs each input from its
manifest context and authenticated observation bytes. Scalar evidence continues to
use its existing resolver version and record format.

## Default workspace allowance amendment (2026-10-08)

A deployment may configure one default workspace allowance in bytes. Approving an access
request then grants it to the workspace that approval creates: an explicit budget row with
zero accounted and reserved bytes, a measurement digest naming the configured policy, and a
strict audit event in the approval's transaction. Approval grants nothing when no default is
configured or no capacity row exists, and it never changes an existing budget. The grant
takes no volume measurement; every reservation still checks the measured floor and
outstanding reserve. An operator plan reviews a granted budget like any other and may raise
it. Without a configured default, the original rule stands: no allowance is implicit.

## Failed scalar attempt release amendment (2026-11-06)

A failed scalar attempt returns its unwritten reserve; the bytes of blobs it committed
stay accounted as charged orphans. A chunk that dedupes against an existing blob charges
nothing and does not hold the reserve. Only a new chunk whose file was installed without
its blob row committing is an unknown outcome, and its reservation keeps the full charge.

That charge is settled from durable state once the owning attempt is released (job body
returned or worker lost, and backend absence proven) and the reservation is still active, which means its job
did not publish with it. Chunk files under the workspace's tree that no blob row names
and that were written before the release are the attempt's possible leftovers. The
operator reconciler removes them under the exclusive volume lock after re-checking that
no blob or manifest source names them, and then returns the remaining reserve. A file no
row references is not retained evidence, so this removal is not scientific orphan
garbage collection, which stays disabled.

## Reservation finish on the database clock (2026-11-08)

Decided for #1907 under ADR-0010. A reservation's `created_at` is the database's `now()`,
and the scalar reconciler measures its age against the database clock, so a reservation's
`finished_at` is written from the database clock too (`clock_timestamp()` in the update
that publishes or abandons it, under the row locks it already holds). No application host
clock enters a reservation's timestamps.

## Scalar leftovers without a file clock (2026-11-08)

Decided for #1914. A chunk file's mtime is the writing host's clock and an attempt's
release is the database clock, so the scalar reconciler never compares the two. Every
writer of a workspace's chunk tree installs and commits its blob row under the shared
volume lock, so under the exclusive lock no install is in flight and every file there
that no blob row names is the leftover of some interrupted install, whichever attempt
made it. An abandon removes all of them, after the same re-check that no blob or
manifest source names them, before it returns its reserve. Removing another attempt's
leftover leaves the accounting whole: that attempt's reservation keeps its charge until
its own abandon. A removal that fails keeps the charge (`needs_operator`), and a later
abandon in the same workspace retries the same files.

## Staged source files (2026-11-15)

Decided for #2035. `POST /api/source-files` stores a file some upload reads before
anyone can say how to read it. It admits the upload route's names (`.csv`, `.tsv`,
`.txt`, `.xlsx`, `.zip`, with `.xls`, `.xlsm` and `.xlsb` refused by name), its 50 MiB
bound and its leading-byte checks, and parses nothing. It reserves as an upload does, with
the staged file's id as the request id, streams and hashes the bytes into
`<request>_*.tmp`, and syncs and renames them to `<request>_staged` inside its command,
so an interrupted stage leaves only the row-less leftovers the upload reconciler removes.

The reservation stays active while the staged row exists. The bytes are then on disk and
still held as unwritten reserve, so admission counts them twice; that over-count covers
the second copy a promotion writes. The upload reconciler skips a reservation a staged
row holds, and the stuck-state report counts one only once its staged row has been expired
for longer than the report's deadline.

A staged file expires seven days after its database `created_at`. Past `expires_at` it
cannot be read, listed or promoted. The ingestion worker's hourly reservation sweep first
deletes the expired rows, skipping one an in-flight promotion has locked, which the next
sweep takes. It then removes their files and abandons their reservations, and only then
reconciles. `DELETE /api/source-files/{source_file_id}` does the same for one
file at once.

`POST /api/upload` with `staged_file_id` in place of a file part reads the staged bytes
under exactly the admission a direct upload of those bytes and that name gets, for the
`file_kind`, `layout_profile` and `assay_reader` it carries, and re-hashes them into its
own temporary file. Its command locks the staged row before anything else it reads, so a
consumed id is refused before the command looks for a duplicate, and deletes the row
inside the savepoint that inserts the upload, whose id is the staged file's id. After the
commit the promotion removes `<request>_staged` under that path's file exclusion, and only
then publishes the staged reservation with the upload's durable path. When the removal
fails the reservation stays active, and a failed unlink also records the path on the
reservation (`upload_cleanup_failures`) in the transaction that writes a `cleanup_failed`
audit row naming it. The upload reconciler, finding the committed upload, removes
exactly `<request>_staged` under the same exclusion before it publishes, and lists it in
`removed_paths`. A removal that fails there is `needs_operator` with
`retained_cleanup_incomplete`, and a `<request>_staged` that is not a regular file is
`needs_operator` with `writer_files_present`; either way the reservation stays active and
the next run retries it. A refusal before
or inside that command, or an answer that the run already holds those bytes, leaves the
staged row, its file and its active reservation as they were. Under the same key, a
consumed id replays the promotion's receipt; under another key it is refused
`409 staged_file_consumed`. A staged file in another workspace, or one past its expiry, is
the generic `404`.

Staging and deletion are audited under target `upload` with `staged: true`.

Staging is limited by `RATE_LIMIT_STAGE` (120 a minute), apart from the upload limit, so a
person can stage hundreds of files for one batch.

Staging records the file's layout fingerprint as its inspection reports it
(`layout_fingerprint`, null for bytes over the preview bound or a name no profile reads).
It also records each table the file holds (`staged_source_file_layouts`), by the sheet it
stands on (none in a delimited file) and its fingerprint: the table each reviewed layout
reads exactly, each table the survey of a workbook's sheets finds, and a delimited file's
drafted table. A sheet whose name a layout cannot name (empty, or over 31 characters)
holds none. The approval job also records exact matches among files already staged in the
workspace (`source-profiles.md`, "Approving"). A batch or a split takes a staged file
under a revision when the file is recorded as holding the table the revision reads: the sheet the revision's layout names,
with the revision's fingerprint. A revision with no fingerprint takes none. A batch checks
this when it is planned and again as each file is placed for ingestion. The read under
the revision then decides: a split whose read refuses the file is refused with the read's
code, and a batch lists the file as failed under it (`source-profiles.md`, "Matching a
file to a profile"). `GET /api/source-files` with `source_profile_revision_id` lists only
the staged files a batch takes under that approved revision, without reading them again;
a revision in another workspace is the generic `404`, and one with no fingerprint lists
nothing. `GET /api/source-files/count` requires `source_profile_revision_id` and answers
`{"count"}`, how many files that listing holds, with the same `404`. Each listed or read
file carries `duplicate`: `ingested` when a data source of the workspace holds its bytes,
`staged` when an earlier staged file does, else null.

### Inspecting and previewing a staged file

Decided for #2036. Two reads of an unexpired staged file, with the staged routes' role
and visibility: a technician of the owning workspace, and the generic `404` otherwise.
Neither writes a row, a receipt or an audit event, and neither applies a suggestion.

`GET /api/source-files/{source_file_id}/inspection` runs the proposer
(`layout-profiles.md`, "Proposer") over the whole file. It returns the draft's
container and the one-based row its header starts at, a sample of the header row, the
units row and the first 20 data rows with their one-based rows and each cell cut to 200
characters, the draft's fields, questions and evidence, and for each of the first 256
channels the draft reads or a question offers (a value column's header, or each
distinct text of a tag column) the five metrics `MetricResolver` scores highest against
it, below the fuzzy threshold too, with each metric's canonical unit. A `.xlsx` also
lists every sheet (name, kind of `worksheet`, `chart` or `other`, hidden, rows and
columns, `unlikely` with its reason, the refusal of one that cannot be read, and its
candidate tables: header row, one or two header rows, units row, last row, first and
last column, and whether a column reads as times) and `groups`, the sheets whose
tables share one header and units row. `sheet=<name>` drafts from that worksheet and
`header_row=<n>` from the header starting at that one-based row; a delimited file takes
`header_row` too. A sheet the workbook lacks, a chart tab, or any `sheet` of a delimited
file is `422 layout_sheet_not_found`; a blank row or one past the sheet or file is
`422 layout_header_row_out_of_range` with the row and the row count. A name that is
not `.csv`, `.tsv`, `.txt` or `.xlsx` returns `layout_container_mismatch`, and bytes
the proposer refuses return its refusal, in place of the draft and still with `200`; a
workbook's refusal still lists its sheets and groups.

The inspection also lists `matches`, the live source profiles whose latest approved
revision the file matches exactly or in part, each with the profile, the revision, the
header cells the revision reads, the new ones and the absent ones, and for a partial
match the body that proposes the adapted revision; `matches_limited` is true when more
profiles were left uncompared (`source-profiles.md`, "Matching a file to a profile").
`layout_fingerprint` is the fingerprint of the table the first exact match reads, else
of the drafted table, and null when there is neither (`layout-profiles.md`, "Layout
fingerprint"). A refused draft still lists the profiles the bytes match exactly. Nothing
is chosen: `sheet` and `header_row` move the draft, and the partial matches drafted from
it, never the exact ones.

`POST /api/source-files/{source_file_id}/preview` takes `{"layout_profile": {...},
"channels": {...}, "timezone": ...}`, at most 520 KiB; `channels` is optional and holds
channel rules as a source profile revision does (`source-profiles.md`, "Channel rules"),
pinned the same way. A profile that is not grammar 1, has the `samples` target, or whose
container does not read the staged name is refused `422` as the upload route refuses it.
Otherwise the producer ingestion runs reads every row of the file, and each channel is
bound through `bind_channel`, the function normalisation calls before it writes a
mapping: by its rule when it has one, else by `resolve_column`. A channel its rule
ignores has no binding and `ignore_reason` names the reason. Rules with a stale pin bind
nothing: the preview carries the `source_profile_rules_stale` refusal and its `rules`,
with no series. A channel stating a unit its metric rule contradicts is bound as the
rule declares and withheld as `layout_unit_conflict`; the preview carries the refusal of
the first such channel by name and still lists every channel, so a review can change the
rule. The response lists each channel, sorted by name, with its column,
unit symbol (null when it reaches the reader's 50-character cut, which may have changed
it), record count, earliest and latest readings (row, hours on the file's own
axis, instant when the file has one, value and text as written, before any unit
conversion), its binding (metric, method, confidence, candidates, unit resolution and
unit) and `withheld`, and the accounting (`layout-profiles.md`, "Executor"), which lists
every row `unread_rows` leaves unread and holds the cells of the first ones, so a review
can show one past the inspection's sample. `withheld` is the reason
`measurement_ineligibility_reason` gives the channel's rows after the ingestion, or null
when run data would admit them or the channel binds no metric, or `layout_unit_conflict`
as above. Rows whose unit did not
resolve, or is of another dimension, are never curated, so run data omits them rather
than listing them as withheld. `channel_ineligibility_reason`
(`services/scientific_eligibility.py`) derives the reason from the binding, the metric's
canonical unit and the active plan, and `tests/test_staged_source_withheld.py` pins it
to the run read. A file the producer refuses is still a `200`, with the code, the message
the ingestion job would show, and the context naming the row, column and cell. A file it
reads that yields no record, or no record of a channel bound to a metric, is refused the
same way, with every channel it reads, the accounting, and the code and context the
ingestion job records (`no_rows_parsed` or `no_columns_matched_metric_catalog`, both
built in `services/empty_ingestion.py`). The ingestion that follows a promotion executes the file
again; the preview skips no check.

Both reads run in the API process, so they admit less than the upload route: at most
5 MiB of delimited text or a 3 MiB workbook, and for the preview at most 300,000
records, the sizes at which a read's heap stays under 300 MiB. Past a bound either read
answers `413 preview_bound_exceeded` with the bound (`bytes` or `records`), its limit
and the count found past it; it refuses the read, not the file, which can still be
promoted and is ingested at the worker's full bounds. The bounds lift when the preview
runs as a worker job after #1993.

`preview_digest` is SHA-256 over `ARTIFACT_V1` canonical JSON of the kind
`layout_preview`, the staged file's SHA-256, the profile digest, the pinned channel rules,
the grammar version, the producer's parser version and timestamp policy, the timezone,
each channel's binding (metric id, unit id, unit resolution, method, `withheld` and the
ignore reason), for each metric a binding
names its row as stored, every column of it, and its unit-evidence fingerprint, and for
each unit a binding names its conversion-tree fingerprint
(`services/scientific_catalog.py`). A change to any other metric or unit, or to a plan
approval that changes no channel's `withheld`, leaves it as it was. Once the file is
read, every catalogue read behind the response and the digest (bindings, `withheld`,
units, the empty-file refusal's catalogue size and the fingerprints) runs in one
read-only `REPEATABLE READ` snapshot (`scientific_read_session`), so the digest hashes
the catalogue the response shows; a snapshot past its budget answers
`503 scientific_read_unavailable` with `Retry-After: 1`. The digest is only returned; no
approval binds to it yet.

Decided for #2049. `POST /api/source-files/{source_file_id}/series` lists the series a
profile that selects none finds in a staged file. It takes `{"layout_profile": {...}}`, a `timeseries` profile with a
`series_key` column or series labels and no `select`; any other profile is
`422 layout_profile_invalid`. It has the preview's role, visibility, body and byte bounds,
is denied to delegated credentials, writes nothing, and returns the file's SHA-256, the
profile digest and each series in file order with its data rows (`layout-profiles.md`,
"Listing series"). A row ingestion would refuse, such as one with no series key, is a
`200` with that refusal and no series.

### Splitting a staged file into runs

Decided for #2049. One instrument file often holds several vessels, as a `series_key`
column of wells or as series labels. `POST /api/source-files/{source_file_id}/split` reads
such a file into one run per series. It runs the command `source_files.split` with the
staged routes' role and visibility, and it and the split read are denied to delegated
credentials. It takes exactly one of `layout_profile`, the profile the series listing
takes, and `source_profile_revision_id`, and a `timezone`, `rows` and `experiment_etags`.
Naming both is `422 upload_layout_conflict`, and neither `422
invalid_source_file_split_request`. A row names one series and exactly one of `run_id`,
`destination` (a planned unit, as an upload names one) and `new_run_name`. It takes at most
96 rows; more is `422 source_file_split_rows_exceeded` with the `limit` and the number
`found`. The route admits the staged name and bytes as a promotion does and lists the
series under the preview's byte bound, so a file past it is `413 preview_bound_exceeded`.
The listing reads the series the rows name (`layout-profiles.md`, "Listing series"), and
anything it refuses, such as a workbook's error value in one of their columns or rows,
refuses the whole split with `422`, the refusal's code and its cell.

A revision is refused as an upload under it is (`source-profiles.md`, "Uploads"): `409
source_profile_revision_not_approved` with its state, `409 source_profile_retired`, `409
source_profile_rules_stale`, or a generic `404` for a revision in another workspace. A
staged file with no record of the revision's table ("Staged source
files") is `422 layout_not_matched`, as a batch row is, checked before the file is read.
The split reads the revision's layout with its `series.select` dropped: a revision is
approved on one series of its example, and each row selects its own. A layout that then
targets samples or names no series is `422 layout_profile_invalid`, as an inline one is. A
read that refuses the file is `422` with the read's code (`layout_cell_error`, for one), as
an inline profile's is. The command checks the revision again under a share lock on its
profile. A retry of a split that committed replays its receipt even once the revision can
no longer be read under.

After receipt replay, the command checks for a data source with the same bytes in the
active workspace, using the staged file's `ingested` duplicate check. A match refuses
the whole split with `409 source_file_duplicate` and `ingested_source` containing the
source's `id`, `name`, and `run_id`. The refusal creates no runs, sources, planned units,
or ingestion jobs.

Before it writes anything the command checks every row, and any failure refuses the whole
split with `422 source_file_split_invalid`, whose `errors` hold one `{pointer, code,
series}` per failing row, its first failing check: `series_not_in_file`,
`series_repeated`, `run_repeated`, `unit_repeated`, `run_name_repeated`, `run_name_taken`
(a run of the workspace has the trimmed name), `run_name_invalid` (blank), `unit_retired`, `unit_bound`,
`experiment_not_editable`, `experiment_legacy_unclassified` and
`experiment_capacity_exceeded`. A run, experiment or unit in another workspace is the generic
`404`. A row's experiment needs its current ETag in `experiment_etags`: absent is `428`, stale
is `412`. Series the rows leave out are not read.

Otherwise one transaction under one receipt consumes the staged file as a promotion does
and inserts one upload, whose id is the staged file's id, and for each row one data source
of that upload and one ingestion job. A source's interpretation is the profile with
`series.select` set to its row's label. A split under a revision records it on every
source, and pins every source's channel rules to it, as an upload under it does. A new run
takes `new_run_name`, and a unit row's new run `<file stem> <label>`. A unit row's job
carries a destination intent as an upload to a planned unit does. The split creates no
planned unit and declares no replicate. Each binding a worker publishes advances its
experiment's revision by one, so an intent expects its experiment at the receipt's revision plus the
bindings of its own split already published. `source_file_split_series` records each row's
position, label, run, source and job under the receipt. A row never changes, and the
database requires its receipt to be a `source_files.split` receipt of its workspace, and a
split's intent to name a job its split recorded.

Each job then runs, publishes and fails alone. Its sources share the upload, so the
upload's status and metadata are the last job's; a duplicate upload of one series answers
with its own source's latest job status and failure. `GET /api/source-file-splits/{split_id}`,
the receipt's result id, returns each series in row order with its run, source, latest job
and that job's status, and for a failed job its code and the message the job detail
shows; the count of jobs pending or running; and the failures grouped by code, the most
frequent first, each with its labels. A split in another workspace is the generic `404`.

### A batch of staged files

Decided for #2046. Moving a team off spreadsheets means ingesting hundreds of files of one
reviewed layout. `POST /api/source-file-batches` runs the command `source_files.batch`
with the staged routes' role and visibility; it and the two batch routes below are denied
to delegated credentials. It takes one approved `source_profile_revision_id`, `rows` and
`experiment_etags`. A row names one staged file, a `timezone`, and at most one of
`run_id`, `destination` (a planned unit) and `new_run_name`; the server never derives a
place from a file name. It takes at most 1,000 rows; more is
`422 source_file_batch_rows_exceeded` with the `limit` and the number `found`.

Before it writes anything the command checks every row, and any failure refuses the whole
batch with `422 source_file_batch_invalid`, whose `errors` hold one `{pointer, code,
source_file_id}` per failing row, its first failing check: `source_file_repeated`,
`layout_not_matched` (the file has no record of the revision's table),
`destination_required`, `unit_repeated`, `run_name_invalid`, `run_name_repeated`,
`run_name_taken`, and a unit row's `unit_retired`, `unit_bound`, `experiment_not_editable`,
`experiment_legacy_unclassified` and `experiment_capacity_exceeded`. A staged file, run,
experiment or unit in another workspace, or a staged file past its expiry, is the generic
`404`; a revision that is not approved is refused as an upload under it is. A row's experiment
needs its current ETag in `experiment_etags`: absent is `428`, stale is `412`. A file
whose bytes are a duplicate, as the listing names them, needs no place and is recorded as
skipped with code `duplicate_ingested` or `duplicate_staged`.

The command records each row in `source_file_batch_files` under its receipt, whose id is
the batch id, with its place, `run`, `unit` or `new_run` (none for a skipped duplicate),
and ingests nothing. Deleting a row's run, or its unit or that unit's experiment, clears the
row's reference and keeps the row and its place. A queued row goes with its data source,
so deleting the run its file was read into deletes it.

`POST /api/source-file-batches/{batch_id}/ingest` runs the next 25 pending rows in row
order, each as its own `uploads.create` command with its own receipt (key
`<batch>:<position>`) that promotes the staged file as `POST /api/upload` does and queues
its own ingestion job. That command first repeats the plan's duplicate check: a file whose
bytes a data source in the workspace now holds is recorded as skipped with
`duplicate_ingested`. It then checks the row's place again; a refusal records the row as
refused with the refusal's code (`not_found` when its run or unit is gone,
`staged_file_missing` when the staged bytes are gone, `layout_not_matched` when the staged
file holds no table the revision reads) and the next row runs. A unit row's
job carries a destination intent under the batch's receipt, so an intent expects its experiment
at the revision the batch saw plus the bindings of its own batch already published, as a
split's do. The client calls the route again while rows are pending.

A row's plan never changes, except that a deleted run's or unit's reference becomes null,
and its outcome is written once. The database requires a row's receipt to be a
`source_files.batch` receipt of its workspace, its staged file to be in its workspace when
it is planned, a queued row to name its data source, and a batch's intent to name a job its
batch recorded.

`GET /api/source-file-batches/{batch_id}`, as the ingest route also answers, returns each
row in order with its place, run, job and status (`pending`, `ingesting`, `ingested`,
`failed` or `skipped`) and, for a failed or skipped row, its reason: the code, and for a
failed job the message the job detail shows and the row, column and cell it names. It
counts each status and groups the reasons by status and code, the most frequent first. A
batch in another workspace is the generic `404`.
