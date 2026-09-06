# Screening plate import

Decision: 2026-09-06. This contract covers the two declared screening modes, the CSV and
mapping the parser accepts, the preview that retains a file, the all-or-nothing commit and
the fenced publication. It does not activate a screening UI: the `screening` capability
stays outside `IMPLEMENTED_CAPABILITIES`, so `FEATURE_SCREENING_ENABLED` cannot be turned
on in this build and every route answers `404 capability_unavailable`.

## Two declared modes

| Mode | What one row means | What publication writes |
| --- | --- | --- |
| `culture_endpoint:v1` | One declared independent culture execution in a previously planned, unbound culture unit; one endpoint sample | One new `Run`, one source slice and acquisition, one `Sample`, the mapped assay results, and the binding of the existing design unit |
| `sample_assay:v1` | One technical assay acquisition of an identified existing physical sample from an existing run | One acquisition and its assay results appended to that sample; never a `Run`, never a condition |

The mode is supplied in the mapping and reviewed. Nothing derives it from plate location,
run name, factor setting or well count. `Run.execution_kind` is `vessel`, `culture_well`
or `unknown`; a culture import writes `culture_well`, every run authored before the
declaration existed holds `unknown`, and nothing infers a kind from scale or name. An
assay well is never a run: it is `Acquisition.placement`, an object with
`schema_version`, `kind: assay_well`, `plate_key` and a canonical `well`, unique per run
with the acquisition's `technical_replicate_label`. Placement and the replicate label are
part of the acquisition's identity and the lineage trigger refuses to change either, so
`ensure_source_segment` takes them at creation or never.

## The four culture well states

For each position a preview names, the study holds exactly one of: `unoccupied` (no
active design unit is placed there), `planned_unexecuted` (a unit is placed there with no
current execution), `executed_no_result` (its execution has no assay result) and
`executed_with_result`. Only `planned_unexecuted` is importable. The states are derived
from `experiment_design_units.placement`, `current_run_id` and the run's assay results;
none of them is stored. A culture unit's placement is the text `plate_key/well`, unique
among the study's active units, so the plate map and the design are the same rows.

## The file

UTF-8 with an optional BOM, at most 16 MiB, at most 500 data rows and at most 12 mapped
metric columns. Headers normalize BOM and outer whitespace and case-fold; a duplicate or
empty header, and a row with more cells than the header, are rejected. The file names no
workspace and no owner: `X-Workspace-ID` remains the sole selector.

Culture required columns are `plate_key,well,sample_code`, optional
`run_name,sample_time_hours,sample_ts_utc,run_origin_ts_utc`. Sample-assay required
columns are `sample_id,assay_plate_key,well,technical_replicate_id`, optional
`acquisition_ts_utc`. A mapping cannot map a structural column of its own mode.
`acquisition_label` is reserved so a mapping cannot claim it as a metric, but nothing
interprets it: like every other unmapped column it is retained verbatim in the item's
original cell text and given no meaning.

Wells are canonical `A01`–`H12` (96) or `A01`–`P24` (384); `A1` and `a01` are the same
coordinate, so a file naming two of them names one well twice and is refused. An
off-plate coordinate is refused against the declared format. An empty mapped cell is no
observation, never zero; a row with no finite mapped value is a problem. A non-finite
number, an undeclared textual censoring (`<0.05`, `ND`, `BLQ`), and any other
non-numeric cell are refused with their own codes. Every row keeps its complete original
cell text in `screening_import_items.original_cells`.

## Time

No supplied physical origin means no invented origin. A row's frame is one of:

- `absent` — no time column. The sample carries no time; all-window reductions still work.
- `relative` — `sample_time_hours` only. Absolute fields stay NULL and the created data
  source records `origin_provenance = relative_frame`.
- `absolute` — `sample_ts_utc` only. That is an observation timestamp, not a culture
  origin, so the run's origin stays NULL.
- `anchored` — elapsed and absolute together. This requires a declared
  `run_origin_ts_utc`, and the two must agree within 1e-3 h; the run then records that
  origin with `origin_kind = declared`.

Naive timestamps are parsed under the mapping's declared timezone through the existing
strict policy, including its DST rules; there is no upload-time default. A sample-assay
`acquisition_ts_utc` is the acquisition's time and never writes the sample's collection
time.

## Preview

`POST /api/experiments/{experiment_id}/imports/preview` is multipart (`file` plus a
`mapping` JSON form field), technician floor, refused for a service identity with
`screening_human_session_required`. It retains the bytes once under workspace ownership
as an `uploaded_files` row under `screening-imports/<uploaded_file_id>/`, hashes them, and
writes only operational rows: one `screening_import_batches` row and one
`screening_import_items` row per resolvable source row. No run, binding, sample or assay
result exists at preview.

The response carries the file and mapping digests, the manifest digest a commit must
repeat, counts, the study's current record and context revisions, the culture plate map,
the first 100 problems and the full problem total. Any problem blocks the commit. Problems
cover the file, the mapping (an unknown metric or unit, or a unit sharing no dimension
with the metric's canonical unit) and the targets: a missing or already-executed culture
unit, a sample reference that names no sample or several in the study's home and reference
runs, a replicate identity already recorded, and the study's position and capacity limits
of 500.

The accepted identity is `(workspace, experiment, mode, file_sha256, mapping_digest,
parser_version)`, a unique key. Previewing the same identity again revalidates the
existing batch in place against current targets and retains no second copy of the bytes;
previewing an identity that already published returns that batch untouched. A preview
expires 24 h after its last validation.

## Commit

`POST /api/imports/{batch_id}/commit` takes an `Idempotency-Key`, and a body naming the
mode, the manifest digest and both expected experiment revisions. It refuses a mismatched
digest or mode, a batch with any problem, an expired preview, a non-editable study, a
changed record revision (412) or context revision, and a retained file whose length no
longer matches. It then queues the batch and returns a 202 reference-only receipt. The
same key with a different batch is a 409 key mismatch; a completed batch returns its
original result reference, so a repeat commit never appends a second set of rows.

## Publication

A worker claims the oldest available admitted batch with a fresh token, commits the claim
so a second worker skips it, and publishes in one transaction. Before writing anything it
re-reads the retained bytes and refuses a digest that changed, re-parses them to the
admitted manifest, restores the initiating credential and rechecks live workspace
authority, credential expiry and the capability, requires the study to still be editable
at the admitted record revision, and re-resolves every target and compares it with the
admitted item. Then, for a culture import, it creates the runs and binds them through the
shared planning path, so the study advances its record and context revision exactly once,
activates if it was planned, and records authored history; for a sample-assay import it
creates no run and touches no condition. Both write one data source per affected run
sharing the retained file, one acquisition per source row, the samples and the assay
results, the per-item published identities, one data revision per affected run, and the
immutable result manifest, before releasing the attempt under its token.

A refusal rolls the whole transaction back and writes only attempt and batch state; a
conflict at row 192 leaves no partial study. A permanent code — a changed target,
manifest, mapping, file, study revision or authority — fails the batch until a new
reviewed user action. Anything else returns it to the queue for at most three attempts. A
lease that stops being renewed is reclaimed and the batch requeued without any scientific
write. After a successful commit the batch is `published` and carries its manifest, which
`GET /api/imports/{batch_id}/result` returns permanently.

Retained preview bytes are not yet charged against the workspace storage reservation, and
nothing yet deletes the bytes of an expired unpublished preview. Both remain open.

## Observation origin

An assay result written on an `assay_results` channel must carry the logical origin
`{kind: assay_result, data_source_id, sample_id, measurement_type_id}`: the acquisition
trigger `fermplot_check_assay_acquisition` refuses any other shape, and
`retained_snapshot` excludes one as `observation_origin_unresolved`. Screening therefore
uses that origin in both modes.

The consequence is explicit: within one sample-assay batch, two technical replicates of
the same sample and the same metric share their logical origin. They stay distinct
observations because the series key is the acquisition, and each replicate has its own
acquisition with its own `technical_replicate_label` and `placement`, its own
`acquisition_source_segment_id`, and a per-run unique index over
`(run_id, plate_key, well, technical_replicate_label)`. Making the origin itself unique
per replicate would need a new `ObservationOrigin` member and an amendment to
`run-data.md`; this contract does not take that.

## Ownership and lineage

`screening_import_batches` and `screening_import_items` carry `workspace_id` directly. An
item repeats its batch's `(id, experiment_id, workspace_id)` and `(id, mode)` in composite
foreign keys, so it can never describe another batch's file, target a unit outside its own
study, or disagree with its batch's mode. A culture target is
`(unit_id, experiment_id, workspace_id)`; a sample-assay target is
`(target_sample_id, target_run_id)` plus `(target_run_id, workspace_id)`, which is why
`samples` gained `(id, run_id)`. The published identities repeat the same shape. A batch
either has all four published columns set or none.

An import has no data source until it publishes, so it never borrows an `ingestion_jobs`
row: `screening_import_batches` carries its own state and `screening_import_attempts`
carries its own fenced claims. A screening sample gets no `sample_imports` row for the
same reason; its generation is the batch, recorded on the item. A published batch pins its
retained `uploaded_files` row with `ON DELETE RESTRICT`.
