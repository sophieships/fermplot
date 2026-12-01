# Upload and file data

`POST /api/upload` (multipart `file`, optional `run_id`, `force_reprocess`, `timezone`,
`file_kind`, `ambr_options`, `layout_profile`, `assay_reader`) checks the file type, stores the source file under
`UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`, one directory per data source, the
sanitised original filename inside), attaches to `run_id` or creates a run, and enqueues
an ingestion job, as one scoped command with a receipt (`uploads.create`). It requires
`Idempotency-Key`; a repeat answers `Command-Replayed: true` with the same body, rebuilt
from the rows its receipt names, and the same key with another file or field is
`409 idempotency_key_mismatch`. A checksum
already attached to the target run short-circuits with `is_duplicate: true` and the
existing ids unless `force_reprocess=true`. An upload that cannot lock its run in time
answers `409 command_busy` with `Retry-After: 1`. Response model
`FileUploadResponse` (`backend/app/schemas/bioprocess.py`). `file_kind` (`timeseries`, the
default, `assay` or `ambr250_station`) picks the parser. A `timeseries` or `assay` upload
is a `.csv` file whose MIME type libmagic reports as CSV or plain text
(`validate_mime_type`); any other type is `415`.

`file_kind=ambr250_station` imports one ambr250 station from a `.zip` built by
`scripts/pack_ambr_station.py`: `VariableIdentifiers.txt`, `ambr250 Experiment.txt` and the
station's `*.all.csv` history members. The route checks the ZIP structure (the local-header
signature and a readable central directory, `validate_zip_upload`) instead of libmagic and
answers `415` when it is not a ZIP. `timezone` is required and names the IANA zone of the
station's naive clock; without it the upload is `422 ambr_timezone_required`, and a name
that is not an IANA zone is `422 upload_timezone_invalid`, as for any upload. The optional
`ambr_options` form field is a JSON object of at most 64 KiB, the `AmbrUploadOptions`
schema in the OpenAPI document:

```json
{"channels": ["pH (pH)", "Temperature (°C)"],
 "interval": {"start": "2020-10-05T21:09:05.6340361", "end": "2020-10-05T21:12:09.5919100"}}
```

`channels` lists the VariableKeys to import; without it the import takes the channels of
`CORE_CHANNELS` (`backend/app/core/ambr/options.py`) that are present and importable.
`interval` is half-open, `[start, end)`: a row is kept when `start <= time < end`, with
both bounds naive ISO-8601 times in the declared clock (up to seven fractional digits) and
`start` before `end`. An unknown key at either level, a wrong type or invalid JSON is
`422 ambr_options_invalid`, and so is `ambr_options` sent with another `file_kind`.

The route opens the ZIP and plans the import before it creates a data source, so a refused
package or option set creates none and answers `422` with a `detail` object holding `code`
(an `ambr_*` code), `message` and context fields that name what was refused, for example
`member` or `basename` for a ZIP member, `refused_channels` (`[{"variable_key", "code"}]`,
such as `ambr_channel_setpoint`) for requested channels, `duplicates` for a repeated
channel, and `start` and `end` for an interval. The codes are raised in `backend/app/core/ambr/`,
and the OpenAPI document declares each with its context fields among the route's `422`
bodies. A refusal found while reading rows, such as `ambr_value_invalid`, fails the ingestion job
permanently with that code as its `error_code`. The same ZIP with the same options on the
same run is a duplicate (`is_duplicate: true`); the same ZIP with different options is
`409 source_interpretation_conflict`.

`GET /api/source-files/{source_file_id}/ambr-channels` reads a staged station ZIP
(`POST /api/source-files`) the way the upload plans it and writes nothing. It answers the
`station` and one row per channel: each `CORE_CHANNELS` key in that order, present or not,
then each other VariableKey a history member names. A row holds `variable_key`, the
catalog's `name`, `units`, `role`, `mode` and `datatype` (null when the catalog has no
single definition), `code`, the `ambr_channel_*` code an upload naming the channel is
refused with (null when it imports), and `default`, true for the channels an upload
without `channels` takes. A file that is not a station ZIP is refused `422` with the
package and catalog codes the upload gives it, and a staged file the caller's workspace
does not hold is the generic `404`. It needs the technician role.

A `timeseries` upload with a `layout_profile` form field, a grammar 1 profile of at most
512 KiB (`docs/contracts/layout-profiles.md`) whose `target` is `timeseries`, is read under
that profile instead of the plain CSV parser; an `assay` upload with a `samples` profile
is read into samples and assay results instead of the plain assay CSV parser. A
`delimited` profile takes `.csv`, `.tsv` and `.txt` files whose MIME type is CSV, plain
text or `text/tab-separated-values`; a `workbook` profile takes an `.xlsx` file that opens
as a ZIP archive (`415` otherwise). A profile that does not validate, or one whose
`target` does not match the `file_kind`, is `422 layout_profile_invalid`; a name the
profile's container does not take is `422 layout_container_mismatch`; an `.xlsx` without
a profile is `422 layout_workbook_profile_required`; and an `.xls`, `.xlsm` or `.xlsb`
is `422 layout_workbook_format_unsupported`. None creates a data source. A file
that does not match its profile fails the ingestion job permanently with a `layout_*` or
plain CSV code naming the cell. The same bytes under another profile on the same run are
`409 source_interpretation_conflict` (`docs/contracts/source-interpretation.md`,
"Profiled table adapter"). `GET /api/upload/limits` reports the profiled extensions,
media types and field bound beside the plain ones, the station extensions
(`station_extensions`), and each analyser reader's name and extensions (`assay_readers`,
`[{"reader", "extensions"}]`).

An `assay` upload with an `assay_reader` form field (one of the `CedexBioHtOptions`,
`ViCellXrOptions` and `NucleoViewOptions` schemas),
`{"reader": "cedex_bio_ht", "analytes": {"GLN2B": "glutamine_conc", "LDH2B": null}}`, reads
a `.txt` Roche Cedex Bio HT export (software 5.0.0.1206, 6.0.0.1905 or 7.0.0.2410) into
samples and assay results. Each test code in the file must be a key of `analytes`; a
metric code reads that test's results as that metric and `null` sets them aside. The
export states no draw time, so the reader sets no sample time: an existing sample keeps
its own, a new one is created untimed, and each result's `metadata.measured_at` holds
its measurement time in UTC. The field sent with another `file_kind`, with a
`layout_profile`, or not validating is `422 assay_reader_invalid` and creates no data
source. A file the reader refuses fails the ingestion job permanently with a `bio_ht_*`,
`layout_*` or plain CSV code naming the row and field; the same bytes under another map
on the same run are
`409 source_interpretation_conflict` (`docs/contracts/source-interpretation.md`,
"Cedex Bio HT reader").

`{"reader": "vi_cell_xr", ...}` reads a `.txt` Beckman Vi-CELL XR 2.06.3 report and
`{"reader": "nucleoview", ...}` a `.csv` ChemoMetec NucleoView NC-200 report, each into one
sample's assay results. `analytes` maps each result line's key, such as
`"Total viable cells / ml (x 10^6)"` or `"Live (cells/ml)"`, to a metric code or `null`, and
must name every result the report holds. The unit is the one the key states; no value is
scaled. A file the reader refuses fails the ingestion job permanently with a `report_*`,
`value_not_numeric`, `timestamp_*` or plain CSV code naming the line
(`docs/contracts/source-interpretation.md`, "Analyser report readers").

`GET /api/source-files/{source_file_id}/assay-reader-keys?reader=cedex_bio_ht|vi_cell_xr|nucleoview`
lists the keys a staged file holds that an upload with that reader must name in
`analytes`, so a form can map them all before the job runs. It answers
`{"schema_version": 1, "id", "reader", "keys": [{"key", "unit"}]}` in file order: for a
Cedex Bio HT export, each distinct test code with the unit of its first row; for a Vi-CELL
XR or NucleoView report, each result line with the unit the reader states for it, or `null`.
It is a technician read of the active workspace with no write; a staged file the caller
cannot see is the generic `404`, and a file over the preview's byte bound is
`413 preview_bound_exceeded`. A file not in the reader's format is `422` with the
reader's refusal and the row it names: `bio_ht_title_invalid`, `bio_ht_version_unsupported`
or `bio_ht_field_count`, `report_format_unknown` or `report_line_invalid`, or
`csv_parse_invalid` for text that is not UTF-8 or holds NUL.

`POST /api/upload/file-kind` (multipart `file`, the first 64 KiB of a CSV is enough) answers
`{"file_kind": "timeseries" | "assay" | null}`: the kind whose parser the header fits, or
`null` when it fits both or neither. The upload form uses it to preselect the kind.

`GET /api/data/normalized` lists one run's stored points with source cell, validation flags
and curated value and quality, narrowed by `quality`, `measurement_type_id` and the
inclusive `start_hours` and `end_hours` when given; the Quality tab reads one metric's
points from it.
