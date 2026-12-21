# Upload and file data

`POST /api/upload` takes multipart `file` and optional `run_id`, `force_reprocess`, `timezone`,
`file_kind`, `ambr_options`, `layout_profile`, `specified_schema`, and `assay_reader`. The route checks the file
type and stores the source file under `UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`).
It uses one directory per data source and keeps the sanitized original filename inside it.
It attaches the file to `run_id` or creates a run, then queues an ingestion job. It does all
of this in one scoped command with a receipt (`uploads.create`).

The route requires `Idempotency-Key`. A repeat returns `Command-Replayed: true` and rebuilds
the same body from the rows its receipt names. The same key with another file or field
returns `409 idempotency_key_mismatch`. If the target run already has a matching checksum,
the route returns `is_duplicate: true` and the existing IDs unless `force_reprocess=true`.
An upload that cannot lock its run in time returns `409 command_busy` with `Retry-After: 1`.
The response model is `FileUploadResponse` (`backend/app/schemas/bioprocess.py`).

`file_kind` selects the parser. Its values are `timeseries` (the default), `assay`, and
`ambr250_station`. A plain `timeseries` or `assay` upload takes a `.csv` file whose MIME
type libmagic reports as CSV or plain text (`validate_mime_type`). A filename that fails
the CSV extension check returns `422 upload_csv_extension_unsupported`. An unsupported
MIME type returns `415`.

`file_kind=ambr250_station` imports one ambr250 station from a `.zip` that
`scripts/pack_ambr_station.py` builds. The ZIP contains `VariableIdentifiers.txt`,
`ambr250 Experiment.txt`, and the station's `*.all.csv` history members. The route uses
`validate_zip_upload` to check the local-header signature and the readability of the
central directory. It skips libmagic. The route returns `422 ambr_zip_extension_unsupported`
for a filename without the `.zip` extension and `415` if the file is not a readable ZIP.

The route requires `timezone` to name the IANA zone of the station's naive clock. A missing
zone returns `422 ambr_timezone_required`. A name outside the IANA zones returns
`422 upload_timezone_invalid`, as for any upload. The optional `ambr_options` form field
takes a JSON object of at most 64 KiB. The OpenAPI document defines it in `AmbrUploadOptions`.

```json
{"channels": ["pH (pH)", "Temperature (°C)"],
 "interval": {"start": "2020-10-05T21:09:05.6340361", "end": "2020-10-05T21:12:09.5919100"}}
```

`channels` lists the VariableKeys to import. Without it, the import takes the channels in
`CORE_CHANNELS` (`backend/app/core/ambr/options.py`) that are present and importable.
`interval` is half-open, `[start, end)`. The import keeps a row when `start <= time < end`.
Both bounds use naive ISO-8601 times in the declared clock with up to seven fractional
digits. Place `start` before `end`.

The route returns `422 ambr_options_invalid` for an unknown key at either level, a wrong
type, or invalid JSON. It also returns that error for `ambr_options` with another `file_kind`.

The route opens the ZIP and plans the import before it creates a data source. If it
refuses a package or option set, it creates no data source and returns `422`. The
`detail` object contains `code` (an `ambr_*` code), `message`, and context fields that
identify the cause. The context fields include the following examples.

- `member` or `basename` identifies a ZIP member.
- `refused_channels` (`[{"variable_key", "code"}]`) identifies requested channels and their
  refusal codes, such as `ambr_channel_setpoint`.
- `duplicates` identifies a repeated channel.
- `start` and `end` identify an interval.

The code in `backend/app/core/ambr/` raises these errors. The OpenAPI document declares each
code and its context fields among the route's `422` bodies. A refusal while reading rows
fails the ingestion job permanently with that code as its `error_code`, for example
`ambr_value_invalid`. The same ZIP with the same options on the same run is a duplicate
(`is_duplicate: true`). The same ZIP with different options returns
`409 source_interpretation_conflict`.

`GET /api/source-files/{source_file_id}/ambr-channels` reads a staged station ZIP
(`POST /api/source-files`) the way the upload plans it and writes nothing. It returns
the `station` and one row per channel. It lists each `CORE_CHANNELS` key in that order,
even when absent. It then lists each other VariableKey a history member names.

Each row holds `variable_key` and the catalog's `name`, `units`, `role`, `mode`, and
`datatype` (null when the catalog has no single definition).
The row's `code` gives the `ambr_channel_*` refusal code for an upload that names the
channel, or null if it imports. The row's `default` is true if an upload without
`channels` takes that channel.

The route needs the technician role. For a file outside the station ZIP format, the
route returns `422` with the same package and catalog codes as the upload. The route
returns a generic `404` for a staged file outside the caller's workspace.

For a `timeseries` upload with a `layout_profile` form field, the reader uses that profile
in place of the plain CSV parser. The field takes a grammar 1 profile of at most 512 KiB
(`docs/contracts/source-interpretation.md`) with `target` of `timeseries`. For an `assay`
upload with a `samples` profile, the reader uses the profile in place of the plain
assay CSV parser. It reads the file into samples and assay results.

A `delimited` profile accepts `.csv`, `.tsv`, and `.txt` files with a MIME type of
CSV, plain text, or `text/tab-separated-values`. A `workbook` profile accepts an `.xlsx`
file that opens as a ZIP archive. If it does not open as a ZIP archive, the route
returns `415`.

For a recurring export, `source_profile_revision_id` names an approved layout and its
channel rules. If a value header repeats or the layout cannot verify its series labels,
the revision applies only to its reviewed file. A different file returns
`409 source_profile_series_review_required`. Stage that file, check the series columns
in the preview, and approve a revision for those bytes.

The following errors create no data source.

- The route returns `422 layout_profile_invalid` if the profile fails validation or its
  `target` does not match the `file_kind`.
- It returns `422 layout_container_mismatch` if the profile's container does not accept
  the file name.
- It returns `422 layout_workbook_profile_required` for an `.xlsx` without a profile.
- It returns `422 layout_workbook_format_unsupported` for `.xls`, `.xlsm`, or `.xlsb`.

A file that does not match its profile fails the ingestion job permanently with a
`layout_*` or plain CSV code naming the cell. The same bytes under another profile on
the same run return `409 source_interpretation_conflict`
(`docs/contracts/source-interpretation.md`, "Profiled table adapter").

`GET /api/upload/limits` reports the profiled extensions, media types, and field bound
beside the plain ones. It also reports the station extensions (`station_extensions`)
and each analyzer reader's name and extensions (`assay_readers`, `[{"reader", "extensions"}]`).

An `assay` upload accepts an `assay_reader` form field. The field takes one of the
`CedexBioHtOptions`, `ViCellXrOptions`, and `NucleoViewOptions` schemas. For example,
`{"reader": "cedex_bio_ht", "analytes": {"GLN2B": "glutamine_conc", "LDH2B": null}}` reads
a `.txt` Roche Cedex Bio HT export into samples and assay results. This reader accepts
software versions 5.0.0.1206, 6.0.0.1905, and 7.0.0.2410.

Each test code in the file must be a key of `analytes`. For a metric code, the reader
uses that metric for the test's results. For `null`, the reader sets them aside. The
export gives no draw time, so the reader sets no sample time. An existing sample keeps
its own time and the reader creates a new sample without a time. Each result's
`metadata.measured_at` holds its measurement time in UTC.

The route returns `422 assay_reader_invalid` if the field accompanies another
`file_kind` or a `layout_profile`, or if it fails validation. A filename with an extension
the selected reader does not accept returns `422 assay_reader_extension_unsupported`.
The route creates no data source in these cases. A file the reader refuses fails the
ingestion job permanently.
The job gives a `bio_ht_*`, `layout_*`, or plain CSV code naming the row and field.
The same bytes under another map on the same run return
`409 source_interpretation_conflict` (`docs/contracts/source-interpretation.md`,
"Cedex Bio HT reader").

`{"reader": "vi_cell_xr", ...}` reads a `.txt` Beckman Vi-CELL XR 2.06.3 report.
`{"reader": "nucleoview", ...}` reads a `.csv` ChemoMetec NucleoView NC-200 report.
Each reader produces assay results for one sample. `analytes` maps each result line's
key, such as `"Total viable cells / ml (x 10^6)"` or `"Live (cells/ml)"`, to a metric code
or `null`. It must name every result in the report. The reader uses the unit that the
key states and keeps the value at its original scale.

A file the reader refuses fails the ingestion job permanently. The job gives a
`report_*`, `value_not_numeric`, `timestamp_*`, or plain CSV code naming the line
(`docs/contracts/source-interpretation.md`, "Analyser report readers").

`GET /api/source-files/{source_file_id}/assay-reader-keys?reader=cedex_bio_ht|vi_cell_xr|nucleoview`
lists the keys a staged file holds that an upload with that reader must name in
`analytes`. The form can use the list to map all keys before the job runs. The route
returns `{"schema_version": 1, "id", "reader", "keys": [{"key", "unit"}]}` in file order.
For a Cedex Bio HT export, it lists each distinct test code with the unit of its first
row. For a Vi-CELL XR or NucleoView report, it lists each result line with the reader's
unit or `null`.

This technician route reads the active workspace and writes nothing. A staged file the caller cannot see returns the generic `404`. A file over the preview's byte
bound returns `413 preview_bound_exceeded`. A file outside the reader's format returns
`422` with the reader's refusal and the row it names.

- Cedex Bio HT format refusals are `bio_ht_title_invalid`, `bio_ht_version_unsupported`, or
  `bio_ht_field_count`.
- Report format refusals are `report_format_unknown` or `report_line_invalid`.
- Text that is not UTF-8 or contains NUL returns `csv_parse_invalid`.

`POST /api/upload/file-kind` takes multipart `file`. The first 64 KiB of a CSV file is
enough. The route answers `{"file_kind": "timeseries" | "assay" | null}` with the kind
whose parser the header fits. It returns `null` when the header fits both or neither.
The upload form uses the result to preselect the kind.

`GET /api/data/normalized` lists one run's stored readings. Each reading includes its
source cell, validation flags, curated value, and quality. The route filters the list
by `quality`, `measurement_type_id`, and the inclusive `start_hours` and `end_hours`
when the caller supplies them. The Quality tab reads one metric's readings from this route.

## Specified schema for scripted exports

Choose **Specified schema** for a time series exported by Python, Excel or Google Sheets.
Use a UTF-8, comma-separated CSV or an XLSX workbook. In Sheets, download the sheet as
CSV or the workbook as Excel. Choose a worksheet if the workbook has several. The upload
form accepts one file for a new standalone run. Review covers up to 5 MiB of CSV or 3 MiB
of XLSX and up to 300,000 readings.

Place the headers in row 1. Each row after that holds readings at one time. This example
puts the time in the middle. Reordering whole columns on the next export is fine.

```csv
Temperature [°C],Time [min],ph [pH]
23.5,0,6.8
23.7,30,6.7
```

- Include one time column. Use `Time [s]`, `Time [min]`, `Time [h]` or `Time [d]` for
  numeric elapsed times. Use `Timestamp` for ISO-8601 timestamps or real Excel date cells.
  Select the time zone used for timestamps that have no offset.
- Use the exact active catalog name or code followed by its unit for each measurement.
  Open **Header format** to look up a metric code and its canonical unit. Use one column
  per metric. For example, `Temperature [°C]` and `temperature [C]` identify the same metric.
  Keep capitalization and use a decimal point. Parentheses around units are also accepted.
- Review each suggested correction. A click applies it to this file only. If there is no
  clear match, correct the header in your export and upload it again.

For the API, stage the file at `POST /api/source-files`. Send `{"timezone":"UTC"}` with
the intended zone to `POST /api/source-files/{source_file_id}/specified-schema`. Add
`sheet` for a workbook and `corrections` for choices the user accepted, for example
`{"Temprature [°C]":"Temperature [°C]"}`. Submit the returned `upload` object as JSON
in the multipart `specified_schema` field of `POST /api/upload`, with the same
`staged_file_id` and `timezone`. A missing `upload` means review is incomplete. If the
catalog or preview changes before upload, review again.

If a reviewed metric or unit changes after upload, ingestion or reprocessing stops with
`source_profile_rules_stale`. A retry still checks the versions from the original review.
Choose **Specified schema**, review the file again, and upload it to a new run. For the API,
stage the file again, repeat the review, and submit the new `upload` object with a fresh
`Idempotency-Key` and no `run_id`. A run that already ingested the same file rejects the
changed interpretation with `409 source_interpretation_conflict`, even with `force_reprocess=true`.
