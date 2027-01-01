# Upload and file data

`POST /api/upload` accepts multipart `file` plus optional `run_id`, `force_reprocess`,
`timezone`, `file_kind`, `ambr_options`, `layout_profile`, `source_profile_revision_id`,
`specified_schema`, and `assay_reader`. The route validates the file, stores it under
`UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`, one directory per source),
attaches it to `run_id` or creates a run, and queues an ingestion job inside one
receipted workspace command (`uploads.create`).

`Idempotency-Key` is required: a matching repeat returns `Command-Replayed: true`, a
mismatched repeat returns `409 idempotency_key_mismatch`, a busy run lock returns
`409 command_busy` (`Retry-After: 1`), and an identical checksum on the same run returns
`is_duplicate: true` unless `force_reprocess=true` (re-uploading identical bytes under
different options, profile, or reader map returns `409 source_interpretation_conflict`).
Exact request/response schemas and `422` refusal codes live in OpenAPI (`/docs`).

## Folders and archives

Drop multiple files, a folder or a ZIP on Upload. The browser reads ZIP entries in
sequence and stages individual files. A folder path identifies the file in the list.
Only the file name is sent for storage. Each ZIP can contain up to 1,000 entries,
50 MiB per file, 128 MiB expanded in total and a compression ratio up to 100 to 1.
The ZIP itself may be up to 50 MiB. Extract nested archives first. Links, paths outside
the archive and encrypted entries are refused. An ambr station package stays intact.

Inspection compares each table with saved workspace layouts and built-in examples.
A possible match needs review. Analyzer reports use the reader identified from their
content, with metric choices for the keys in the full file. Approving a layout saves a
workspace profile. The other files must match that revision exactly before they can use
it. This browser remembers analyzer choices for your account and workspace when the
reader, keys and units match. It also remembers manual choices between time series
and assays for CSVs with the same layout fingerprint.

Check the proposed run for each file. Suggestions come from the file name, reactor folder,
sheet or vessel names across the inspected table. If several files share only a reactor
folder, confirm that they belong together. Repeated reactor names across folders or
drops need a separate choice for each experiment. A saved workbook layout uses its own
sheet for the run proposal. For runs created on the same day you can make one choice
to add to the existing runs or create new ones, then adjust individual rows.

Confirm any saved series selection before importing it. When no CSV measurement column
matches a metric, review the column mapping. For a table with several vessels, import
the individual runs first, then review the layout and split the table. Matching vessels
use the run IDs from that folder and drop. Check each destination before submitting.
For layouts that cannot split, export separate files.

Confirm the ready files together. An unreadable or unresolved row stays out of the import.
Select files and assign them together when their names differ but they belong to one run.
A duplicate names the earlier file. For a partly imported file, choose Review unread
series to split the remaining vessels under the original layout. If a job fails,
choose Review again to restage the original file on this page. A new, empty run with
only failed imports leaves the default list until you retry it.
Remove deletes the staged copy. If you leave early, Upload lists the files still staged
from your last drop in this browser.

The first staged upload for a new run sends `new_run_name` to `POST /api/upload`.
Subsequent files use the returned `run_id`. Each upload has its own idempotency key.
Leave the page open while the browser submits the files.

## Event logs

On a run’s **Events** tab, choose **Import events**. A scientist can select a delimited
table or one Excel worksheet, choose the header row and select **Read columns**. After
changing the sheet or header, read the columns again. Select a time column, an event label
or notes column, and the time format. Use the run name column for a file covering several
runs. Each name must match one nonarchived run in the workspace. Otherwise, leave the
run selector on **This run only**.

The events layout profile uses the time column, the tag as the label and an optional
series key as the run name. Other columns, including volumes and triggers, are ignored.
The preview lists skipped rows, including empty notes, labels longer than 50 characters,
unmatched run names and invalid times. A malformed table can prevent the whole read.
Select files up to 11 MiB with at most 5,000 nonblank rows. The API request limit is
16 MiB including Base64 encoding.

- Timestamps with offsets keep their instant. Supply an IANA time zone for local clocks.
  Choose day first or month first for local dates. A date that requires the opposite
  order stops the entire import. For these formats, check the original dates before
  converting a mixed column to all text or all Excel dates. Ambiguous and nonexistent
  local times are skipped.
  Hour 0 is the start of the run. Negative hours are allowed. Elapsed events follow the
  run origin and can plot before the run has an absolute origin.
- Exact catalog names, codes and aliases are matched without regard to case or surrounding
  spaces. Edit the mapping in the preview. Unknown labels keep their text and start
  unassigned. Every change carries a calculation warning because any event can anchor
  a window. Events at the same time keep file order.
- The filename and sheet identify a log within one run or, for a run name column, across
  the workspace. Give unrelated logs different filenames. Importing an unchanged log
  again adds no events. Revisions match repeated labels in order after matching exact
  label and time pairs. Row position can match remaining corrections only for unprotected
  events in files with no skipped rows.
- Check changes and removals before confirming. Runs omitted from the file keep their
  events. Hand edits and links to phases, samples and saved responses are protected.
  A new row matching the kind and time of a manual event or another log keeps the
  existing event. Unassigned events also have to match the label. If another source
  already records an inoculation at a different time, check both times in the preview.
  Invalid rows prevent removals. Empty notes alone do not.
- Each imported event records the file hash, name, sheet and row. Keep the original file
  because event imports do not store a copy of its bytes.

The preview and confirmation routes are documented in OpenAPI under
`/api/runs/{run_id}/event-import`. The event table API and the Events tab implement
[issue #441](https://github.com/sophieships/fermplot/issues/441) in
[the import service](https://github.com/sophieships/fermplot/pull/1256) and
[the Events tab](https://github.com/sophieships/fermplot/pull/1274).

## Watched folders

[Start the watcher](../../docs/folder-watch.md) with an exclusive `files:stage` token.
The client sends the workspace header, a persistent idempotency key, and multipart
`file`, `folder`, `watch_path` and `version` fields to `POST /api/source-files`. The folder is a
display name. A random per-file identifier persists in the local queue. Its workspace,
issuer, folder and filename determine the version group. Use `inbox_path` with the returned
group digest to list linked staged copies. Version numbers are client labels only.
Staging checks small files against saved layouts and library examples. For larger
files up to 50 MiB, staging keeps the folder, version and reader hints from a bounded
header sample. Review shows the same worker progress and cancellation controls as
a manual import. The receipt contains only a reference. An authorized workspace member
can list the unexpired arrivals with `GET /api/source-files?inbox=true` and review the
staged bytes. Each changed version has its own staged ID and seven-day lifetime.
Promotion preserves the group digest and version in upload metadata. The inbox links
the latest successful or processing upload in the group to its run. A matching
checksum also links to an existing run in the same workspace, including a manual
import. Review opens the same folder import list using staged IDs. It checks accepted
readers and vessel labels before confirmation. Header hints alone cannot make a file
ready. A failed new run stays out of the run list. After a failed job consumes a staged
copy, send a corrected export or upload the original manually to choose another layout.

Each folder credential has its own `RATE_LIMIT_STAGE` budget including malformed
or denied attempts. Excess requests receive 429 before audit or body processing.
A workspace holds up to `INBOX_MAX_FILES` (500) unexpired arrivals totaling at most
`INBOX_MAX_BYTES` (2 GiB). A 409 `inbox_full` leaves the copy queued for retry.
The two inbox limits apply only to folder uploads. All uploads still reserve space
on the retained volume.

## Upload modes

- **Plain CSV (`file_kind=timeseries` or `assay`):** `.csv` files with CSV/text MIME type.
  `POST /api/upload/file-kind` inspects up to 64 KiB to preselect `timeseries`, `assay`,
  or `null`.
  A labelled numeric time series can be opened even when no metric matches.
  In the run's Mappings tab choose a metric, confirm the unit and reprocess.
  The layout checkbox extends that decision to identical unassigned columns
  in the same workspace, including future uploads.
  For an untimed plate, use `file_kind=assay` with a `well` or `sample` column
  followed by numeric columns. Put units in brackets or parentheses. A long
  assay table can also omit both time columns. The run shows the sample names and
  reported values in a table. The assays export includes them in `endpoints.csv`.
  An assay cell may hold line breaks inside quotes. The file is refused, with the starting
  row, when a quote never closes or when a record that spans lines has text after a closing
  quote. A stray quote that a later row closes at the end of a cell is valid CSV and reads
  as multiline text.
- **Layout and source profiles:** attach a grammar-1 `layout_profile` (≤ 512 KiB) or an
  approved `source_profile_revision_id` for `.csv`/`.tsv`/`.txt`/`.lvm` (`delimited`) or `.xlsx`
  (`workbook`; `.xls`/`.xlsm`/`.xlsb` are refused). Profiles with ambiguous repeated
  headers require per-file series preview approval. `GET /api/upload/limits` reports
  allowed extensions, media types, and size bounds.
  For BioLector delimited tables with a Type column, confirm that M rows hold readings.
  The preview lists K and R rows as unread with their original row numbers. Only these
  declared types may differ in width. Check the named row if another type occurs or
  an M row differs from the header width.
  For identical headers down a sheet, choose separate tables or confirm one continuous
  run when no titles or separate units rows intervene. A title in the first cell just
  above a header names that series. Untitled tables use their header row numbers.
  Check the proposed ranges, preview the first series, then assign series to runs.
  If times run across the columns, confirm the time row above the named channels.
  The selected readings show the original row and column of each cell. Each column
  of times and measurements counts as one record row in the preview totals.
  For a numeric table without a header, choose the time column and scale. Row 1 is
  a measurement. The column numbers identify the channels for mapping. For a table
  with notes, check the header row, expanded group names, and any units below them.
  For vessel columns, confirm the groups before selecting **Split into runs**. For
  a workbook with a matching table on each vessel sheet, choose **Assign matching
  sheets to runs**. Check the names and row counts, choose a destination for each
  vessel, and submit once. Hidden tabs stay out of this group.
  Check **Left out of readings** for comments and identifiers. A time series does
  not store sample names as assay identities. A long table with a tag, a value and
  an engineering unit uses each row's unit for that tag.
  Confirm the time scale on a LabVIEW X axis. Pair a slash-separated date
  with an explicit UTC clock and choose day or month first when both fit.
  If acquisition time or run duration is the only clock, confirm that it
  measures process time. For integration and retention times, supply a
  separate sample collection time. Use original readings for a table that
  reports means, standard deviations and replicate counts.
  **Import choices** shows constant labels and values. Steady measurements and
  setpoints stay in the readings. Choose **Not imported** to leave one out, or
  **Identifier** to use a label as a check on the file. Check the rows labeled as
  blanks, standards, controls or rejected injections in the preview.
  Choose the table by its source rows or columns. Tables can start below
  instrument notes. When a well name repeats on different plates, select
  plate and well together. Sample IDs used at only one time stay together.
  Process states and operator names on a steadily increasing clock default to
  one run. Select a label to preview a separate series. Confirm unknown labels
  and sample IDs that recur at different times. A return to zero starts one new
  run per vessel across all channels. Reference rows cannot restart the clock.
  Review a saved layout again for new control or rejection labels, or if a
  previously unique sample name appears at several times. When a profile
  name is taken, review the suggested numbered name before approval.
  Repeated key-value preambles appear as metadata ranges in table selection.
  A named quality column applies to its measurement. A single generic quality
  column applies to the whole row. If each measurement has a separate quality
  column directly after it, the columns pair in that order. Bad readings are
  omitted. Questionable readings stay in the series as suspect. Check counts
  and row numbers in the preview. For OPC quality bytes, 0–63 mean bad,
  64–127 mean uncertain and 192–255 mean good. Confirm binary codes and
  check low status codes when the column does not say quality. Review
  repeated values such as −999 and 9999 even on sensors with quality marks.
  The preview lists excluded rows and unreadable cells together. A changed
  file with new quality marks or missing codes needs its own review.
- **ambr 250 station ZIP (`file_kind=ambr250_station`):** ZIP built with
  `scripts/pack_ambr_station.py` containing `VariableIdentifiers.txt`,
  `ambr250 Experiment.txt`, and `*.all.csv`. Requires an IANA `timezone` for the station's
  naive clock. Optional `ambr_options` (≤ 64 KiB JSON) selects `channels` (defaulting to
  present `CORE_CHANNELS`) and a half-open `[start, end)` naive ISO-8601 interval.
  `GET /api/source-files/{source_file_id}/ambr-channels` previews importable channels and
  per-channel refusal codes without writing.
- **Analyzer readers (`file_kind=assay` + `assay_reader`):** supports Roche Cedex Bio HT
  `.txt` (`cedex_bio_ht`, software 5.0.0.1206 / 6.0.0.1905 / 7.0.0.2410 — exports omit
  draw times so `metadata.measured_at` records UTC measurement time), Beckman Vi-CELL XR
  2.06.3 `.txt` (`vi_cell_xr`), and ChemoMetec NucleoView NC-200 `.csv` (`nucleoview`).
  `analytes` must map every key in the file to a metric code or `null` (ignore);
  `GET /api/source-files/{source_file_id}/assay-reader-keys?reader=...` lists required
  keys on a staged file.

`GET /api/data/normalized` lists stored readings with source cells, validation flags,
curated values, and quality, filtered by `quality`, `measurement_type_id`, and inclusive
`start_hours`/`end_hours`.

## Review a staged file

The unified worker inspects and previews staged files up to 50 MiB. The same parser
limits apply as at ingestion, including 2,000,000 readings and the workbook expansion
and cell limits. A preview counts every reading and retains the displayed samples and
channel endpoints. For small CSV time series in a folder, the client requests an
inline inspection with `Prefer: return=representation`. Only CSV files up to 512 KiB
can use that path. The CSV reader validates every cell and keeps the first reading.

For each reason that readings were left out, the preview shows up to 50 cells. Send
the same preview or specified-schema request with `omission_offset` set to 50 for the
second page, 100 for the third, and so on. The worker reads the file again for a page
that is not in the recent results. Paging does not change the preview digest.

Inspection, preview and specified-schema requests return the result directly when the
worker finishes quickly. For a longer read, or with `Prefer: respond-async`, a `202`
response supplies `job_id` and `state`. Read `GET /api/source-files/{source_file_id}/jobs/{job_id}`
until it returns the original result or a refusal. A `DELETE` at the same path requests
cancellation. These routes require technician access in the active workspace. Promotion,
deletion and the expiry sweep remove the request and result with the file.

## Specified schema for scripted exports

Use **Specified schema** for UTF-8 comma-separated CSV or XLSX exports from Python, Excel,
or Google Sheets. Put headers in
row 1 (column order may vary across exports):

```csv
Temperature [°C],Time [min],ph [pH]
23.5,0,6.8
23.7,30,6.7
```

- Include one time column: `Time [s]`, `Time [min]`, `Time [h]`, `Time [d]`, or
  `Timestamp` (ISO-8601 or Excel dates, with upload timezone for naive values).
- Name each measurement column with an active catalog metric name or code and its unit in
  brackets or parentheses (one column per metric, decimal point).
- Via API: stage at `POST /api/source-files`, review at
  `POST /api/source-files/{source_file_id}/specified-schema` (supplying `timezone`,
  optional `sheet`, and accepted `corrections`), and pass the returned `upload` object in
  `POST /api/upload` (`specified_schema`) with the same `staged_file_id` and `timezone`.
- If a reviewed metric or unit changes after upload, ingestion stops with
  `source_profile_rules_stale`; re-stage, re-review, and upload to a new run with a fresh
  `Idempotency-Key`.
