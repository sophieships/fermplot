# Source interpretation and ingestion

Rules governing how uploaded files are parsed into timestamps, elapsed hours, verbatim source text, acquisitions, and profiled layouts.

## Value fidelity and parsers

- **Verbatim raw text and numeric parsing:** `measurements_raw.value_raw` and `time_raw` preserve the exact CSV cell text after `utf-8-sig` decoding; numeric values are parsed from that text. Typed workbook cells store the shortest decimal round-tripping the binary64 value. Decimal commas (`1,5`) and underscores (`1_000`) are rejected as non-numeric, and recognized missing-value markers (`""`, `NA`, `N/A`, `NaN`, `null`, and the others in `MISSING_MARKERS`, `backend/app/core/numeric_cells.py`) are never read as zero. Other text, including `-`, `nd`, and `<LOD`, refuses a plain CSV with `value_not_numeric`; a layout profile can declare more markers. An infinity refuses a plain CSV or profiled table with `non_finite_value`; only ambr histories keep it, as `pos_inf` or `neg_inf`. Any value overflowing finite binary64 after canonical unit conversion fails the ingestion job with `non_finite_value`.
- **All-or-nothing parsing:** `fermplot_csv_v3` reads all selected columns or refuses the entire file without dropping bad cells, naming the failing row, column, and cell text. Assay CSV headers are matched positionally after stripping BOM and whitespace (retaining source spelling).
- **Supported adapters:**
  - Plain time-series CSV (`fermplot_csv_v3`) and plain assay CSV.
  - ambr 250 station ZIP (`ambr250_pegasus003_v1`, `ambr_naive_iso8601_100ns_v1`).
  - Profiled tabular time-series (`fermplot_table_v2`) and samples (`fermplot_samples_table_v2`) using grammar-1 layout profiles.
  - Analyzer readers (`cedex_bio_ht`, `vi_cell_xr`, `nucleoview`) configured via `assay_reader` JSON (`≤ 64 KiB`).
- **Immutable source interpretation:** a source's parser and interpretation parameters never change in place; uploading or reprocessing a conflicting interpretation for an active source in the same run returns `409 source_interpretation_conflict`.
- **Value-fidelity oracle:** `docs/contracts/fixtures/value-fidelity/` pins end-to-end CSV fidelity from raw storage through run-data and comparison reads.

## Timestamps, run time origin, and clock alignment

- **Excel dates.** The production reader, python-calamine, [rounds numeric date cells to milliseconds](https://docs.rs/calamine/0.38.0/src/calamine/datatype.rs.html#797-812). The test dependency [openpyxl also uses millisecond precision](https://openpyxl.readthedocs.io/en/stable/datetime.html). Preview and ingestion use the same rounded timestamps. For example, two dates 1.001333 seconds apart can read as 1.002 seconds apart.
- **Closely spaced readings.** For each selected timestamp column, fermPlot compares the original numeric dates of consecutive readings in file order. Preview and completed ingestion name the first pair less than 1 millisecond apart in a single note for that file. Identical dates, text timestamps and differences explained by floating-point or decimal formatting of an exact millisecond step do not trigger the note. To keep finer timing, export the original timestamps as CSV or ISO-8601 text.
- **Batch and split outcomes.** A batch shows recovery controls and failure reasons first. When several files have closely spaced readings, one explanation accompanies a list of affected files and row pairs, 50 files per page. A split shows one note for the first pair encountered in file order across successfully ingested series. Ingestion details retain each job's own pair, including when the file exceeded the preview limit.
- **Time zone localization:** naive source timestamps are localized in the upload's validated IANA time zone and converted to UTC. Nonexistent or ambiguous local times (DST transitions) are refused without shifting.
- **Run time origin and atomic rebasing:** `runs.origin_ts_utc` and `runs.origin_kind` (`declared` or `derived`) are co-null. For timestamped sources, `time_hours = (ts_utc − origin_ts_utc) / 3600`. Without an explicit declaration, fermPlot derives the origin from the earliest absolute timestamp across successful time-series ingestions. When a concurrent or later upload introduces an earlier timestamp, publication checks the locked run origin against the origin used during parsing. It then moves the derived origin backward and rebases existing timestamp-shaped rows atomically while leaving elapsed-only rows untouched (`backend/app/services/run_time_frame_publication.py`).
- **Projected instants:** a declared origin projects `origin + time_hours` onto elapsed-only (`Time (h)`) rows with `time_source = 'projected'`; projected instants keep elapsed-source duplicate semantics.
- **Declared clock alignment:** `PUT` / `DELETE /api/data-sources/{data_source_id}/clock-alignment` (`{"kind": "run_zero"}`, no offset) declares that a `source_relative` source's `0 h` matches the run's `0 h`. Changing an alignment increments `runs.data_revision`.

## Duplicate timestamps and acquisition identity

- **Timestamped sources.** Ingestion refuses duplicate absolute timestamps within one source channel. When distinct Excel dates less than 1 millisecond apart round to the same instant, the `duplicate_timestamp` refusal names both rows and explains the rounding. Identical dates keep the ordinary duplicate message.
- **Elapsed-time sources:** multiple rows sharing `time_hours` in one acquisition are preserved and returned in deterministic `(data_source_id, row_index)` order.
- **Acquisition identity:** each source channel creates a distinct acquisition by default even when two channels map to the same metric. Sharing an acquisition across sources requires an explicit segment mapping and compatible native coordinate frame.

## Layout and source profiles

A **source profile** pairs a grammar-1 layout profile with optional channel rules (`metric` binding or `ignore_reason`) as numbered immutable revisions.

- A pending revision links to an unexpired staged copy of its example in the same workspace by SHA-256. When several copies match, review uses the one that expires last. When no copy remains, the reviewer can stage the same bytes again.
- A technician or higher can decide a proposed revision once. Approval requires a human session, the example bytes, and the digest of a successful preview of that revision with its rules and time zone. A newer approved revision prevents approval of an older proposal. Rejection leaves the latest approval in place. Retired profiles cannot advance.
- For numeric elapsed time, preview and ingestion check each selected clock against its header and any declared units row. Blank cells and missing markers use the profile’s scale. A vessel letter in “Time D” and the phrase “Time of day” supply no scale. A different scale or an unreadable explicit unit refuses the entire file with `layout_unit_conflict`, including when the uploader selects a revision explicitly. An unsupported unit requires a corrected export.
- If only the units row or a clock’s stated scale changes, review names both units and proposes a new revision of the original profile. A header and units row that specify different scales must be corrected before approval. A bare “Std” label does not identify a units row. The new scale applies only after approval.
- The preview identifies the layout actually read by its fingerprint. For stacked files, sampled rows identify the selected block, other read blocks, declared unread blocks, and lines outside the blocks. The sample covers the first 20 lines and the selected header through the first 20 data lines.
- Upload review previews the chosen revision or proposed replacement against the staged file before upload or approval. An approved exact match remains eligible for upload when preview returns `preview_bound_exceeded`. A file that requires series review must have a successful preview before approval. A replacement in a workbook with multiple sheets requires an explicit sheet choice, even when only one sheet has a detected table. Changing the sheet or header row inspects the table again and requires a successful preview of the replacement for that profile. A layout match does not verify identifiers outside the profile.
- Preview accounting shows the first 20 nonblank cells in the first 20 preamble rows of the selected sheet, file or block. It samples the time and value cells of up to eight readings on each of the first three physical rows that yielded readings, in file order. Each cell reports its one-based row, zero-based physical column and first 200 characters. `first_column` gives the zero-based physical column where the table starts. The review displays both coordinates starting at one. These samples do not change the layout fingerprint or stored records.
- A second export previews the same layout and rules independently. Its digest cannot authorize the original approval. Review and approval leave ingestion to the upload or batch command.
- A layout fingerprint identifies the table. Automatic source profile reuse also checks how the layout identifies its series. A sole exact match preselects in upload review unless another profile requires series review.
- A row key or a block marker identifies a series in the file. For side-by-side series, every value header must be distinct and contain its assigned label as a case-sensitive token with no other series label. Letters, digits, underscores, periods and hyphens belong to a token. Text in parentheses or brackets does not count. The reviewed `dasgip-53-columns` library layout fixes its abbreviated vessel labels. That exception requires the exact library layout apart from the series selected.
- A repeated value header, even when another copy is unread, or an unverified series assignment restricts the approved revision to the SHA-256 of its reviewed example. Another export with the same table requires `series_review`. Upload review shows the preamble and requires a person to assign the columns, preview the selection and approve a revision on that file. Neither matching column positions nor preamble text verifies a series.
- A replacement logger can have a new label during manual review. The selected series must still be present. The file must keep the same number of series and the same column count for each retained label.
- When the same measurement header appears more than once, review uses the header in the selected block. For an unlabeled measurement with several clocks, the reviewer chooses its value column and its time column. Changing the value column clears the time choice. Repeated sample headers require distinct assignments to their metrics.
- Blocks share one set of column assignments. If the reviewed block has repeated measurement headers, a split can use that revision only for that block. Otherwise, each additional block with repeated measurement headers needs its own review.
- An upload naming the old `source_profile_revision_id` for different bytes returns `409 source_profile_series_review_required` before creating a run or source. The revision’s batch listing and count exclude those files. Batch planning, ingestion and splitting under that revision require a matching table and the reviewed bytes. An explicit inline `layout_profile` supplies a manual mapping for one request and confers no approval on later files.
- Staged multi-run files can be inspected, previewed, and split into per-run sources atomically before ingestion.

## Specified-schema uploads

[The export format](../../backend/docs/UPLOAD.md#specified-schema-for-scripted-exports) is an opt-in
contract for one time series. Reading the first row assigns each column its role for this file.
A UTF-8 byte order mark and surrounding whitespace are ignored. A unique active metric name or
code and a compatible catalog unit symbol or controlled alias bind exactly, with case preserved.
Duplicate headers, repeated metrics, missing or incompatible units and ambiguous names block upload.

A suggested correction needs a click. A unique capitalization difference such as `pH` for
`ph` qualifies even for a short metric code. Other corrections can change one alphabetic word
of at least four letters. Allow one insertion, deletion, substitution or adjacent transposition,
or two when both words have at least ten letters.

Preserve separators, numbers, setpoint roles and recognized species words.
Only a swap of two adjacent letters can suggest a spelling
correction to a species word. A tie between metrics gives no recommendation.

Unit suggestions are limited to
common Celsius spellings and a lowercase liter denominator. Suggest `Timestamp` or `Time` only when one
column name differs by a single edit and any numeric scale matches exactly.

Preview compiles the file into a wide grammar-1 table with the original headers, time position
and accepted corrections. Promotion rechecks the worksheet, headers, corrections, catalog pins
and preview digest after looking for an existing command receipt. The immutable interpretation
contains the pinned rules and corrected headers. Ingestion and reprocessing retain the original
column and unit text in raw rows. Mapping uses the confirmed unit. Stale pins stop ingestion.
