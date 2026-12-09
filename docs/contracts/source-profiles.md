# Source Profile Contract

**Related contracts:** `docs/contracts/layout-profiles.md`,
`docs/contracts/source-interpretation.md`, `docs/contracts/metric-identity.md`,
`docs/contracts/scientific-unit-evidence.md`, `docs/contracts/workspace-writer-inventory.md`

A source profile is a workspace's reviewed reading of one lab file layout, approved once
and reused for every file of that layout. It is private product data: a profile, its
revisions and the staged example files they were proposed on belong to one workspace
(`workspace-ownership.md`). `app/services/source_profile_reads.py` holds the reads,
`app/services/source_profiles.py` holds the command handlers, and
`app/api/endpoints/source_profiles.py` holds the routes.

## Revision body

A profile's **layout** part decodes the bytes using a grammar 1 layout profile
(`layout-profiles.md`), frozen into the interpretation of every
source read under it, so changing it changes what the bytes mean. The **channel rules**
part (metric, unit, ignore) becomes ordinary metric mapping rows that a reprocess can
change. A revision can also declare `sample_order` as `reading_before_sample` or
`reading_after_sample`. The balance reads this declaration from the published generation
of the run's volume source. A revision's body is canonical JSON with `layout` and, when
supplied, `channels` and `sample_order`. The database generates its SHA-256
(`body_digest`).

## Samples layouts

A `samples` layout can read one `sample_volume` column and one `withdrawal_kind`
column alongside its sample code, time, and analyte columns. The volume role declares
`unit` as `L`, `mL`, `uL`, `µL`, or `μL`. The reader stores the positive volume in mL.
This is the volume withdrawn from the vessel.

The kind role accepts codes and their space-separated labels. A profile can also map
lab labels to codes with its `labels` object. The reader strips and case-folds both
the labels in the profile and the cells it reads. A blank or missing marker uses
`withdrawal_kind_default:v1`. An unknown label refuses the read with
`unknown_withdrawal_kind`, the row, column, value, and reason.

Preview reads a saved samples layout with the same sample volume and kind checks as
ingestion. It lists the analyte readings by metric code.

## Channel rules

`channels` is keyed by the exact channel name the producer emits, the raw row's
`column_name`; there is no fuzzy matching inside a profile, and a channel with no rule
goes to the metric resolver. A rule is one of:

- `{"action": "metric", "metric_id", "unit_id", "metric_fingerprint", "unit_fingerprint"}`:
  the channel is that metric in that unit. `metric_fingerprint` is the metric's row as
  stored (`metric_row_fingerprints`) and `unit_fingerprint` the unit's conversion tree
  (`unit_tree_fingerprints`), both as they stood when the rule was reviewed. A rule may
  leave out `unit_id`, and then has no `unit_fingerprint`: it binds the metric only, and
  the channel takes the unit its file states as a channel of that metric with no rule
  does, so a unit the catalogue does not resolve waits at unit review. A rule that sends
  a `unit_fingerprint` without a `unit_id` is a `422` validation error.
- `{"action": "ignore", "reason"}`, with `reason` one of `setpoint`, `controller_output`
  and `not_wanted`: the channel keeps its raw rows and normalises to nothing.

A metric-only rule uses the channel's reported unit. A rule that chooses a unit can bind
a channel that states no unit or resolves to the chosen unit.
A rule choosing a registered gas reference can also bind a header with a compatible
liter scale, time base, and any stated temperature or absolute pressure. Gas-flow
metrics require a unit admitted to the `mol/h` tree. A rule also checks for a gas-flow
unit in a trailing bracketed or parenthesized header suffix when the layout reads the
unit elsewhere or leaves it unspecified. A unit conflict refuses the read with
`layout_unit_conflict`, naming the `column`, the file's unit (`value`) when present, and
the rule's (`declared_unit`). A setpoint marker in the channel label or the source value
header prevents a rule from assigning measured gas flow. The read refuses with
`channel_rule_setpoint_mismatch` and leaves the channel unbound.
When extending a profile, review opens that channel's rule so the operator can choose a
setpoint metric or ignore the channel.
The preview carries the refusal with every channel listed. Ingestion under an approved
rule that now refuses names the column and fails without retry, before storing mappings
or readings.
The check runs on the channels the read takes readings from; a column with no readings
binds nothing and stores nothing.
The [normalization binding order](metric-identity.md#channel-rules) gives kept mappings
precedence on reprocess.

A preview or proposal may send a metric rule without its fingerprints; the server pins
each missing one to the catalogue as it stands, and keeps one the client sent, so a rule
copied from a revision keeps the pin it was reviewed against. A rule naming a metric that
is not active, or a unit the catalogue does not hold, is `422 channel_rule_invalid` with
the `channel` and the `field`. A proposal that binds a setpoint to a measured gas-flow
metric or chooses an inadmissible unit also returns `422 channel_rule_invalid` with
`field` (`metric_id` or `unit_id`) and `reason` (`setpoint_needs_setpoint_metric` or
`gas_unit_not_molar_flow`). A revision read returns the pinned rules.

A rule is **stale** when the metric row or the unit tree it pins is no longer the
catalogue's, and a revision with a stale rule is stale. A stale rule never falls back to
the resolver: every place that would apply it refuses with `source_profile_rules_stale`
and `rules`, one entry per stale rule, sorted by channel, naming its `channel`,
`metric_id`, `unit_id` (null for a rule that names no unit) and which of `metric` and
`unit` changed (`stale`). The repair is a new revision whose rules are pinned again.

## Profiles and revisions

`source_profiles` holds the profile: its name, unique within the workspace for good, a
`record_revision` that every committed change advances by one, and `retired_at`.
`source_profile_revisions` holds its numbered revisions, from 1, unique per profile. A
revision belongs to its profile's workspace through a composite foreign key.

A revision records the example it was proposed on: the staged file's SHA-256, the IANA
zone it was previewed in, and the preview digest the server computed under its layout
(`preview_digest`, null when the preview could not read the file at all), and the layout
signature and fingerprint of the table the layout found in it (`layout_signature`,
`layout_fingerprint`, `layout-profiles.md`, "Layout fingerprint"), null when the layout
could not read it. A revision is `proposed`, then `approved` or `rejected` once, with who
decided and when. An approval
also records the digest of the preview the approver saw (`approved_preview_digest`); the
proposal's digest stays.

The database refuses a revision inserted in any state but `proposed`, a revision inserted
or decided on a retired profile, any change to a revision but that one decision, any
delete of a revision or a profile, any profile update that changes its identity, name or attribution
or does not advance `record_revision` by one, and any update of a retired profile
(`source_profile_revision_immutable`, `source_profile_frozen`). Attribution columns hold
the audit actor name.

## Proposing

A proposal, at creation or later, names a staged file in the workspace
(`source_file_id`), the layout, optional channel rules (`channels`), an optional
`timezone` and an optional `sample_order`. A revision read returns the sample order
or null. The server pins the rules, previews the file under the layout and the rules
before the command (`read_staged_file`) and records the file's SHA-256, the zone, the
digest and the layout fingerprint; the client sends none of them. A layout the preview
refuses is still a valid proposal and cannot be approved. A file over a preview bound is
`413 preview_bound_exceeded`; a layout that is not grammar 1 is `422
layout_profile_invalid`.

A later revision names the profile's current record revision in `If-Match`
(`"source_profile:<id>:<record_revision>"`, the `ETag` of a profile read and of every
profile command): absent is `428`, stale is `412`. A retired profile takes no revision.

## Approving

Approval takes the `preview_digest` the approver saw and a staged file holding the
example's bytes (`source_file_id`). The file may be staged again after the first copy
expires; a file whose SHA-256 is not the example's is `409
source_profile_example_mismatch`. A revision with a stale rule is `409
source_profile_rules_stale`, checked before the preview and again inside the command.
The server previews the file again under the revision's layout, rules and recorded zone,
and refuses `409 preview_digest_mismatch` when the digest differs from the one sent, and
`409 source_profile_preview_refused`, with the preview's refusal, when the preview
carries one. Changing the rules, a bound metric's catalog entry, or the species
definition of a bound metric or its reporting basis can stale an approval. The command
rechecks the digest if the catalog
changed after preview validation and holds the validated catalog epoch through the
approval commit.

Approval queues one `source_profile_tables` job in the approval transaction. The job
carries the approving principal and receipt, with the revision ID as its payload
argument and dedupe key. It reads unexpired staged files in the revision's workspace
within the preview limits of 5 MiB for delimited files and 3 MiB for workbooks. It
reads files in ID order and records exact matches by sheet and fingerprint as it scans.
A file can hold one record per sheet and fingerprint. Each committed chunk records its
last processed file, even when none matched. A retry resumes after that file. The scan
skips unreadable files and layout refusals. If the revision is no longer approved on a
live profile, the job succeeds and keeps any matches it already recorded.

Each workspace has one slot for these jobs. A claim has a 60-second lease renewed
every 20 seconds and a 10-minute wall deadline. Database errors, other attempt errors,
worker stops, lapsed leases and wall deadlines retry up to three total attempts, with
delays of one and two seconds.

Approval requires a human session or the development persona under `AUTH_MODE=disabled`.
The preview and the command both check this requirement and answer
`403 session_credential_required` if it fails. The proposer may approve their own revision.

Rejection takes no digest. A decided revision refuses a second decision with `409
source_profile_revision_decided` and its state. A retired profile takes no decision.

## Retiring

Retirement is one-way: a retired profile takes no revision, no decision and no upload,
and keeps its name and its history.

## Uploads

`POST /api/upload` takes `source_profile_revision_id` in place of `layout_profile`; naming
both is `422 upload_layout_conflict`, and a revision in another workspace is a generic
`404`. The server reads the layout from the revision, freezes it into the source's
interpretation exactly as an inline layout would, and records the revision on the data
source (`data_sources.source_profile_revision_id`, a same-workspace composite foreign key
frozen with the other interpretation columns). The upload's command checks the revision
under a share lock on its profile, after its replay step (`workspace-writer-inventory.md`,
step 5): it must be approved, on a live profile, with no stale rule, otherwise `409
source_profile_revision_not_approved` with its state, `409 source_profile_retired` or `409
source_profile_rules_stale`. A retirement or a catalogue change that commits first refuses
a new upload, and a retry of a committed upload replays its receipt. The upload response
names the profile and the revision it is read under (`source_profile`: the profile's `id`
and `name`, the revision's `id` and `revision_number`), null for a source read under no
profile. Each source that `GET /api/runs/{run_id}/data-sources` lists names it the same
way. A split takes the revision in place of its inline layout, with the same refusals, and
records it on each series' source (`retained-scientific-inputs.md`, "Splitting a staged
file into runs").

A multipart upload or staged promotion can use an approved revision when the file declares different units from the reviewed example, provided the file satisfies the revision's layout and channel rules.

A new run that an upload or a batch's unit row creates without a caller's name takes the
file's stem. Read under a revision whose layout names a sheet, from a staged workbook that
held tables on more than one sheet when it was staged, it takes `<stem> (<sheet>)`, the
stem cut so the name stays within 255 characters.

The source's rules pin (`data_sources.channel_rules_revision_id`) starts at the same
revision. `GET /api/runs/{run_id}/data-sources` returns that current pin as
`channel_rules_revision_id` and sets `rules_stale` when any rule in the pinned revision
is stale. An unprofiled source has a null pin and `rules_stale` is false.
Normalisation reads the rules from the pinned revision and nowhere else, so a
plain reprocess applies the rules the source was last pinned to, never the profile's
latest revision. A catalogue change between the upload and its job fails the job with
`source_profile_rules_stale` and the stale rules, a failure an operator retries once the
rules are reviewed again; the job never resolves those channels instead. How a rule
becomes a mapping is in `metric-identity.md`, "Channel rules".

## Applying newer rules

`POST /api/data-sources/{data_source_id}/channel-rules` with
`{"source_profile_revision_id"}` is the one write that moves a source's rules pin. It
pins the source to that revision and queues a reprocess on the ordinary reprocess path,
answering `202` with the job as a reprocess does. The revision must be approved, in the
caller's workspace, on a live profile, with no stale rule, as for an upload; it must be a
revision of the profile the source was read under (`409 channel_rules_profile_mismatch`)
whose layout part is identical to the one the source was read under (`409
channel_rules_layout_mismatch`: a different layout is a new upload), and newer than the
pinned revision (`409 channel_rules_revision_not_newer`, naming the pinned revision as
`channel_rules_revision_id`). A revision whose rules ignore every channel the source holds
(its parser-column acquisition segments) that has no kept mapping with a
metric is `409 channel_rules_ignore_every_channel`: the reprocess would curate nothing and
keep the old readings. A source read under no profile is `409 channel_rules_source_unprofiled`, and a
source with active ingestion work is `409 ingestion_already_active`. A source or a revision
in another workspace is a generic `404`. The command locks the source row before it reads
the pin, so of two overlapping applies the later one compares against the earlier one's
pin.

The interpretation (`source_profile_revision_id`) never changes. The database admits a
rules pin only to the revision the source was read under or to an approved revision of
the same profile with the same layout part, and a changed pin only to a revision of a
profile that is not retired (`data_source_channel_rules_revision`). A reprocess that fails
keeps the prior readings, mappings and effective sample order. The pin names the rules
the next reprocess reads. A successful reprocess publishes the newer pin's order along
with its readings. The command records the pin's before and after in an audit row on the
data source. The reprocess preserves kept mappings ("Metric mappings" in `metric-identity.md`)
and writes the others again under the new rules. A duplicate of a source already in the
target run under the same interpretation answers with that source, whichever revision or
inline layout it was read under.

## Matching a file to a profile

A person reviews one profile per layout; a later file of that layout needs no review.
The staged file's inspection (`retained-scientific-inputs.md`, "Inspecting and
previewing a staged file") lists the profiles it matches as `matches`, and the server
never picks one. Each live profile is compared by its latest approved revision only, and
only when that revision has a layout fingerprint, so a revision approved before
fingerprints were stored is never matched. At most 64 are compared, the most recently
approved first, against a file of their container kind; `matches_limited` is true when
more were left out. Exact matches come first, then partial ones, each by profile name.
Each match names the sheet its revision's layout reads (`sheet`, null for a delimited file).

- **Exact.** The file read under the revision's layout, with every container check,
  gives the revision's fingerprint: the same decode facts, the same header cells in the
  same order and positions, the same units row and, for a two-row header, the same group
  row. A workbook is read only where the
  inspection's survey finds a table with the revision's header on the revision's sheet.
- **Partial.** The file decodes as the revision's layout decodes it (the drafted header
  row splits the same under the revision's encoding and delimiter, or a workbook's
  header takes as many rows), and that row holds one of the revision's time headers and
  one of its value or analyte headers, with another set of columns. `known` lists the
  file's header cells the revision reads, `new` the others and `absent` the revision's
  cells the file lacks; a repeated cell pairs occurrence by occurrence. A workbook table
  on a sheet of another name is a partial match with nothing new or absent.
  `next_revision` is a body for `POST /api/source-profiles/{profile_id}/revisions`: the
  revision's layout with the file's header, each known column keeping its role with its
  time column moved to where the file holds it, each other column taking the draft's
  role, and a workbook's sheet set to the drafted one; the revision's channel rules for
  the known headers, or every rule for a long table, whose channels are tags; the staged
  file as the example; and the revision's example zone and sample order. It is null when
  the draft leaves a new column's role to a question, or the adapted layout is not grammar 1. Proposing it
  is an ordinary proposal, previewed and approved as any other.
- **None.** Nothing is listed.

When two profiles match exactly, both are listed and a person chooses. A client applies an
exact match by naming its revision in `source_profile_revision_id` on an upload, a batch
or a split, the only ways a match reaches ingestion. A batch or a split takes a staged file
under a revision when the file is recorded as holding the table that revision reads: the
sheet its layout names, with the revision's fingerprint (`retained-scientific-inputs.md`,
"Staged source files"). A workbook whose two sheets match two revisions is taken under
either, and one in which only another sheet matches is not. The read under the revision
then decides. Ingestion still reads every cell under the revision, so a taken file that
fails one of the executor's checks fails its job with the cell, as any upload does, and a
batch lists it under that code. A revision with a stale rule is still listed; the upload
refuses it with `409 source_profile_rules_stale`.

## Library

`backend/app/profile_library/` is the public library: one directory per export layout of an
instrument's software, named by its entry id. An entry holds `entry.json` (software, version, the
profile's default name, the skeleton's file name, and its origin: the public export it was
approved on, with URL, SHA-256, licence and attribution, the documentation that settled
the layout, and the export's `accounting`: the rows it reads, excludes, leaves unread and
finds blank under the layout), `profile.json` (the layout and any timeseries channel rules), a
skeleton made by `scripts/layout_skeleton/` that holds no real value, and `records.json`, the
records the layout reads from the skeleton. For a samples target, `records.json` holds the
samples and their assay results. Channel rules and the `analyte` roles in samples layouts refer
to metrics by `code` and units by `symbol` or alias, so entries work across deployments. An
analyte role declares a unit when the file omits it. A timeseries rule may leave the unit for
review, as gas flow columns do when their spelling names no reference state. A workbook
skeleton holds the one worksheet the layout reads, every blank row of it, and the first
table rows that fit. `tests/test_profile_library.py` reads every skeleton under its entry,
compares the result with `records.json`, and requires the export's excluded, unread and
blank row counts and no more rows read than the export's.
`app/services/profile_library.py` reads and resolves entries, and
`app/api/endpoints/profile_library.py` holds both routes.

`GET /api/source-profiles/library` lists the entries by id in the offset form, with
software, version, container kind, target and how many timeseries channel rules the entry has. It is a
global read open to any authenticated caller.

`POST /api/source-profiles/library/{entry}/import` with `source_file_id`, an optional
`timezone` and an optional `name` creates a profile in the caller's workspace whose first
revision proposes the entry, on the path of `POST /api/source-profiles`: the server resolves
the rules, previews the caller's staged file under the entry's layout and rules, and records
the file's SHA-256, the zone and the digest. The name defaults to the entry's, and a name
the workspace has used is `409 source_profile_name_taken`. Each metric rule resolves its
code to an active metric and its symbol, when it names one, to a catalogue unit or alias,
pinned as they stand.
A code or symbol the catalogue lacks, or a unit that does not share the dimension of the
metric's canonical unit, refuses the whole import with `422 library_rules_unresolved` and
`rules`, one entry per problem sorted by channel, naming its `channel`, `field` (`metric`
or `unit`), the `value` the entry names and the `reason`. Catalog lookup and dimension
checks use `unknown` or `incompatible`. Invalid gas-flow rules report
`setpoint_needs_setpoint_metric` or `gas_unit_not_molar_flow`.
An import is all or nothing. An unknown entry is a generic `404`. A samples entry uses the
samples preview and approval path. When the layout defines a `series_key` column, the request
can supply `series` with a `select` value from that column to propose a profile for one series.

A library profile is never applied unreviewed: the imported revision is `proposed`, and
only the approval above, by a person on their own session with a staged file holding the
example's bytes, lets an upload name it.

## Routes and permissions

Every write needs workspace `technician` and runs through `run_scoped_command`. Create,
import, propose and channel-rule apply create a profile, a revision or a reprocess job and
require an `Idempotency-Key`; retire, approve and reject change a row the request names
and take the key when sent, and the runner mints it otherwise (`conventions.md`,
"Idempotency keys"); every read but the library list needs `viewer`. No route is open to a
delegated credential (`DENIED_OPERATIONS`). A profile or revision in another workspace is a
generic `404` on every route. The list is paginated newest first per `conventions.md`; a
profile read names its latest approved revision and, on each revision, how many data sources
were uploaded under it (`source_count`). Both the profile and revision detail reads
return `pinned_source_count`, the number of sources whose current rules pin names the
revision, and `stale_rules`, the revision's stale rules in the same form as the
`source_profile_rules_stale` refusal. A revision with no stale rules has an empty list.

`GET /api/source-profiles/{profile_id}/revisions/{revision_id}/sources` lists the
workspace's sources whose current rules pin names that revision. Each row gives the
source `id`, `run_id`, `run_name`, and `filename` (null when there is no file).
The list returns `data_sources`, `total`, `limit`, and `offset`, ordered oldest first
by creation time and ID. Like the run's data-sources list, it defaults to a limit of
100 and accepts a limit from 1 through 200 and a nonnegative offset.

| Route | Operation |
| --- | --- |
| `POST /api/source-profiles` | `source_profiles.create` |
| `POST /api/source-profiles/library/{entry}/import` | `source_profiles.import_library_entry` |
| `POST /api/source-profiles/{profile_id}/revisions` | `source_profiles.propose_revision` |
| `POST .../revisions/{revision_id}/approve` | `source_profiles.approve_revision` |
| `POST .../revisions/{revision_id}/reject` | `source_profiles.reject_revision` |
| `POST /api/source-profiles/{profile_id}/retire` | `source_profiles.retire` |
| `POST /api/data-sources/{data_source_id}/channel-rules` | `data_source.channel_rules.apply` |
| `GET /api/source-profiles`, `GET .../{profile_id}`, `GET .../revisions/{revision_id}` | reads |
| `GET .../revisions/{revision_id}/sources` | sources pinned to the revision's rules |
| `GET /api/source-profiles/library` | global read |
