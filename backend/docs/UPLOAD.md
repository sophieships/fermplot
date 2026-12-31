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

## Upload modes

- **Plain CSV (`file_kind=timeseries` or `assay`):** `.csv` files with CSV/text MIME type.
  `POST /api/upload/file-kind` inspects up to 64 KiB to preselect `timeseries`, `assay`,
  or `null`.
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
  Instrument acquisition, integration and retention times describe the assay.
  Supply the sample collection time for the process curve. Use the original
  readings for a table that reports means, standard deviations and counts.
  Use **Setpoint** to leave out a constant target. Check the rows labeled as
  blanks, standards, controls or rejected injections in the preview.
  Choose the table by its source rows or columns. Tables can start below
  instrument notes. When a well name repeats on different plates, select
  plate and well together. A return to zero within a vessel starts a new run.
  Repeated key-value preambles appear as metadata ranges in table selection.
  A named quality column applies to its measurement. A single generic quality
  column applies to the whole row. If each measurement has a separate quality
  column directly after it, the columns pair in that order. Bad readings are
  omitted. Questionable readings stay in the series as suspect. Check counts
  and row numbers in the preview. For OPC quality bytes, 0–63 mean bad,
  64–127 mean uncertain and 192–255 mean good. Confirm binary codes and
  review unknown codes or repeated values such as −999 and 9999. A changed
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
