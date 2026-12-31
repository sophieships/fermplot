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
content, with metric choices for the keys in the full file.

## Watched folders

[Start the watcher](../../docs/folder-watch.md) with an exclusive `files:stage` token.
The client sends the workspace header, a persistent idempotency key, and multipart
`file`, `folder`, `watch_path` and `version` fields to `POST /api/source-files`. The folder is a
display name. A random per-file identifier persists in the local queue. Its workspace,
issuer, folder and filename determine the version group. Use `inbox_path` with the returned
group digest to list linked staged copies. Version numbers are client labels only.
Staging checks the file against saved layouts and library examples within the usual
preview bounds. The receipt contains only a reference. An authorized workspace member
can list the unexpired arrivals with `GET /api/source-files?inbox=true` and review the
staged bytes. Each changed version has its own staged ID and seven-day lifetime.
Promotion preserves the group digest and version in upload metadata. The inbox links
the latest successful or processing upload in the group to its run. A matching
checksum also links to an existing run in the same workspace, including a manual
import. Failed imports remain eligible for retry.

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
  An assay cell may hold line breaks inside quotes. The file is refused, with the starting
  row, when a quote never closes or when a record that spans lines has text after a closing
  quote. A stray quote that a later row closes at the end of a cell is valid CSV and reads
  as multiline text.
- **Layout and source profiles:** attach a grammar-1 `layout_profile` (≤ 512 KiB) or an
  approved `source_profile_revision_id` for `.csv`/`.tsv`/`.txt` (`delimited`) or `.xlsx`
  (`workbook`; `.xls`/`.xlsm`/`.xlsb` are refused). Profiles with ambiguous repeated
  headers require per-file series preview approval. `GET /api/upload/limits` reports
  allowed extensions, media types, and size bounds.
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

## Specified schema for scripted exports

Use **Specified schema** for UTF-8 comma-separated CSV or XLSX exports from Python, Excel,
or Google Sheets (review caps: 5 MiB CSV, 3 MiB XLSX, 300,000 readings). Put headers in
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
