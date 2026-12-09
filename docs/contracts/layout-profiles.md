# Layout Profile Contract

**Related contracts:** `docs/contracts/source-interpretation.md`,
`docs/contracts/run-data.md`

A layout profile declares the facts an export's file cannot settle about itself.
`app.core.layout_profile` validates a profile, executes it over a file's bytes, and
drafts one from them for a person to review. An upload carries one in its
`layout_profile` field, or names an approved source profile revision that holds one
(`source-profiles.md`), and `app.core.profiled_table` reads a stored file under the
profile its source's interpretation holds (`source-interpretation.md`, "Profiled table
adapter"). A `samples` profile on an assay upload is read by `app.core.profiled_samples`
instead (`source-interpretation.md`, "Profiled samples adapter"). The executor reads
every cell of every declared column, or refuses the whole file with a code that names
the rule and a context that names the cell; it infers nothing. Under series labels it
reads only the selected series' columns ("Series labels"), under a series key only the
selected series' rows ("Rows"), under blocks only the selected series' block ("Blocks"),
and it leaves the rows `unread_rows` names unread ("Unread rows"). No model is called. The package imports nothing
from `app.api`, `app.models`, `app.db` or `app.services` (`backend/.importlinter`).

## Grammar version 1

The schema is closed and frozen. An unknown field, a value of the wrong JSON type
(`true` or `"1"` for a number) or a value outside its list refuses the profile with
`layout_profile_invalid`. Its context lists up to 20 problems, each with its location.

| Field | Values |
| --- | --- |
| `grammar_version` | `1` |
| `container` | `kind` `delimited`; `encoding` `utf-8` (a BOM is optional), `utf-16` (a BOM is required), `cp1252` or `latin-1`; `delimiter` `comma`, `semicolon`, `tab` or `pipe` |
| | or `kind` `workbook`; `sheet`, the sheet's name (1 to 31 characters); `header_rows` `1` or `2` |
| `header.find` | The ordered header cells: 1 to 4,096 of them, none with surrounding whitespace |
| `units` | `none`, `in_header` (a trailing `(…)` or `[…]` in the header cell) or `row_below_header` |
| `number` | `decimal` `.` or `,`; `missing`, extra missing markers added to `read_cell`'s set, none blank, padded or repeated ignoring case |
| `columns` | One role per header cell, in header order: `columns[i]` is the role of `header.find[i]` |
| `shape` | `wide` or `long` |
| `series` | Optional: `{"select": "<key>"}`, the one series a `series_key` column, the value columns' labels or the read blocks pick |
| `unread_rows` | Optional: `{"column": <position>, "texts": ["<text>", …]}`, the data rows left unread ("Unread rows") |
| `blocks` | Optional: `{"read": [{"marker": "<text>", "series": "<text>", "header": ["<cell>", …]}, …], "unread": ["<marker>", …]}`, tables stacked in one file ("Blocks") |
| `target` | `timeseries`, or `samples` for an assay upload ("Samples") |

Column roles:

- `time`, with `time` one of `{"kind": "timestamp", "format": …}`,
  `{"kind": "elapsed", "unit": "s" | "min" | "h" | "d"}`, `{"kind": "elapsed_hms"}` or
  `{"kind": "elapsed_date", "epoch": "<YYYY-MM-DD>", "format": …}`.
- `value`, with `time_column`: the zero-based position, in `columns`, of its time
  column. Side-by-side tables name their time columns; nothing is "nearest on the left".
  It may declare `series`, the label of the series it belongs to ("Series labels").
- `identifier`, `series_key`, `tag` and `unit`.
- `unread`, with `reason` `text`, `comment` or `other`, for a column that cannot be
  read as numbers. A numeric channel nobody wants is a `value` column.
- `sample_code` and `analyte`, only under `target` `samples`. An `analyte` names its
  `metric` code (1 to 50 characters) and may declare its `unit` (1 to 50 characters),
  neither with surrounding whitespace.
- `sample_volume`, `withdrawal_kind` and `sample_storage`, only under `target` `samples`.
  A `sample_storage` column reads labels by default. Set its `origin` to `lab_preset`
  or `measured` to read Celsius numbers.
  See [samples layouts](source-profiles.md#samples-layouts).

Timestamp formats: `iso8601`, `dd.mm.yyyy hh:mm:ss`, `mm/dd/yyyy hh:mm:ss am/pm` and
`mm/dd/yyyy hh:mm`. `iso8601` is `strict_timestamp`'s ISO-8601 policy (`parse_iso`), the
plain CSV parser's. In the others, one or more spaces separate the date from the clock,
day, month and hour take one or two digits and minutes and seconds take two. Seconds may
carry a fraction of one to six digits after `.`. `am/pm` is a space and then `AM` or
`PM` in either case, with an hour from 1 to 12. `mm/dd/yyyy hh:mm` has no seconds and a
24-hour clock from 0 to 23. The declared format settles day-first against month-first.

An `elapsed_date` time is elapsed time written as a date and time in one of these formats:
the hours from its `epoch`'s midnight. `epoch` is an ISO date, `YYYY-MM-DD`. Under epoch
`1899-12-30`, the zero of spreadsheet date serials, `1899-12-30 20:51:19` is 20.855 hours
and `1899-12-31 01:00` is 25; a time before the epoch is negative. A time with an offset
refuses with `timestamp_format_invalid`, and so does one outside the format. A typed
workbook cell refuses with `layout_cell_type_mismatch`: calamine reads a date serial
below 1 as a time of day and counts serials below 61 from 1899-12-31, so a typed cell
counts from no one epoch. An elapsed time written as a decimal number of days, such as
` 1.38888888888889E-03` or `.0430555555555556`, is `elapsed` with `unit` `d`.

A profile also refuses when:

- Any text in it holds a NUL character, which no stored JSON or text column can hold.
  The refusal names the field.
- `columns` and `header.find` differ in length.
- No column is a time column, or a value column names a position that is not one.
- Its time columns count from more than one zero; a profile has exactly one.
  `elapsed` and `elapsed_hms` columns share the run's elapsed zero, every `timestamp`
  column names its own instant, and an `elapsed_date` column counts from its epoch's
  midnight. So `timestamp` columns go only with each other, `elapsed` and
  `elapsed_hms` likewise, and `elapsed_date` columns only with others of the same
  epoch. The refusal names the first time column and the first that differs from it.
- A blank header cell is not `unread`.
- More than one column is a `series_key`, or `series` is set without one, a series
  label or blocks.
- A value column declares a series label and another does not; or the profile is not
  `wide` and `timeseries`, has a `series_key` column, or selects a label no value column
  declares. Each names a value column, or the selected label.
- A `wide` profile has no value column, has a `tag` or `unit` column, or repeats a value
  column's header text within one series. Value columns of different series labels may
  share a header text.
- A `long` profile has other than one `tag` and one `value` column, more than one
  `unit` column, or `units` other than `none`.
- A `timeseries` profile has a `sample_code`, `analyte`, `sample_volume`, `withdrawal_kind` or `sample_storage` column.
- A `samples` profile is not `wide`, has other than one time column and one
  `sample_code` column, has a `value`, `tag` or `unit` column, has no `analyte` column,
  names one metric in two analyte columns, or has more than one column for either
  [withdrawal role](source-profiles.md#samples-layouts).
- `unread_rows` names a `column` past the header, or lists no text, more than 100, or a
  text that is blank, over 100 characters, padded with whitespace or repeated.
- `blocks` does not hold together, or the profile's other fields do not fit it
  ("Blocks").

`canonical_json` is the profile's full JSON-mode dump, defaults included, with sorted
keys, no whitespace and non-ASCII kept (`UTF8_COMPACT`, the form the ambr250 options
use), except that a value column without a series label has no `series` key, a profile
without unread rows no `unread_rows` key, and a profile without blocks no `blocks` key, so
a profile stored before any of them existed keeps its canonical form and digest. Missing
markers, unread texts, read blocks and unread block markers are stored sorted, so key
order, marker, text or block order and a spelled-out default do not change it.
`profile_digest` is the SHA-256 hex digest of its UTF-8 bytes.

### Series labels

Some wide exports write several vessels side by side, each vessel's name inside its
columns' names, spelled differently from column to column. A label profile describes such
a file: every value column declares its series label, 1 to 100 characters with no
surrounding whitespace, and `series.select` names the label read. The label is the
profile author's declaration and need not appear in the header text; nothing matches it
against the header. A label profile without `select` is valid, so a split can list its
series ("Listing series"); executing it over more than one distinct label refuses with
`layout_several_series` at the first value column of the second label.

The executor reads the value columns whose label is `select` and the time columns they
name. The value columns of other series, and the time columns no selected value column
names, are accounted for by the profile and never read: no cell rule applies to their
cells, so a bad cell in one series refuses only that series' reading. The container's rules, the header,
the units row, `identifier` columns and the row accounting still cover the whole file. So
do the workbook checks made before any column is read, because calamine reads the whole
sheet: a NUL, a bound, or a date or duration serial calamine cannot convert refuses every
series, naming its cell. A
data row is read when any of its cells holds content, an error value or a formula with no
cached value included, whichever series it belongs to. The
records, clocks and refusals of the selected series are those of any wide profile.

### Unread rows

Some exports hold a row of readings with no time, such as a feed's composition between a
strain's samples. `unread_rows` declares such rows by a label: `column` is the zero-based
position, in `columns`, of the column that holds it, and `texts` lists 1 to 100 cell texts
of 1 to 100 characters. A data row whose cell in that column, trimmed, equals one of the
texts exactly, case included, is unread: counted, never read. No time, value, identifier,
series key or tag cell of it is read, so no cell rule applies to them: a blank time, or a
workbook's error value, formula with no cached value or scaled number in it, does not
refuse. The container's rules still cover it, as they cover every row. A
row is never unread because its time is blank: a blank time under a value in any other
row refuses with `time_missing`.

Every listed text must label a row. After the last row, a text that no data row holds
in the column refuses the file with `layout_unread_text_absent`, naming the `column`, its
`column_position` and the first such `text` in sorted order, so a profile carried to a file
without the row it names keeps no silent rule. Under a workbook profile the file is the
sheet read. A samples read and the series listing leave the same rows unread and refuse
the same way. Adapting a reviewed layout to another set of columns moves `column` to where
the file holds that header cell; when the file lacks it, no adapted layout is offered.

### Blocks

Some exports stack several tables in one delimited file, each below a marker line: a
DASware export writes one `[TrackData1]` to `[TrackData4]` block per vessel, each with
its own header, between `[Info]`, `[Profiles]` and `[Events]` blocks. `blocks` declares
them. `read` lists 1 to 1,024 blocks, each read as one series, and `unread` up to 1,024
markers of blocks that are counted and never read. A marker is 1 to 100 characters with
no surrounding whitespace, declared once across `read` and `unread`. A read block's
`series`, a part of its marker, names its series; without it the marker does, and no two
read blocks name one series. A read block's `header` is the header it holds, one cell per
column, with no surrounding whitespace, blank cells only at `unread` columns and, in a
`wide` profile, no value column's text twice; without `header` the block holds
`header.find`. `columns` gives the roles of every read block's header.

A marker line is a line whose first cell, trimmed, is a declared marker and whose other
cells are blank. A block runs from its marker line to the next empty line, which holds
nothing but whitespace, to the next marker line or to the end of the file. A line of
blank cells, such as `"";"";""`, is not empty: it stays in its block, and in the read
block it is a blank row. Every line is accounted for:

- A line with a non-blank cell in no block, before the first marker line or after an
  empty line, refuses with `layout_block_undeclared`, naming its `row` and its first
  non-blank cell as `value`. A marker the profile does not declare starts no block, so
  it refuses here.
- A declared marker that marks no block refuses with `layout_block_absent`, naming the
  first such `marker` in sorted order.
- An unread marker may mark several blocks. A read marker marks one, or
  `layout_block_repeated` names the `marker`, its `rows` (the first 20, one-based) and
  `row_count`.

Every read block holds its header, whichever series is read: the header is found within
the block as "Delimited container" finds it in a file, and `layout_header_not_found` or
`layout_header_cell_unnamed` there also names the block's `marker`. A header repeated in
another block is not a repeat. Its header row and units row tokenize, and its data rows
tokenize strictly with the header's field count. The
executor reads the block whose series `series.select` names. Without `select` it reads
the only read block; more than one refuses with `layout_several_series` at the second
read block's marker line in file order, with `row`, its series as `value`, `first_row`
and `first_value`. No cell of an unread block or of another read block's data rows is
read, so a bad cell in one block refuses only its series' reading. Within the read block,
every rule of a profile without blocks holds. The listing ("Listing series") names each
read block's series, so a split reads each block into its own run.

A profile with `blocks` refuses when it is not `delimited` or does not target
`timeseries`, has a `series_key` column, a series label or `unread_rows`, or selects a
series no read block names; and when a marker is padded or declared twice, a read block's
`series` is not part of its marker or names another block's series, or a read block's
`header` breaks the rules above. Each problem names the field or the read block.

## Executor

`execute(data, profile, *, timezone, origin_ts_utc=None, origin_kind=None)` returns a
`ParseResult`. A refusal has `success` false, `error_code`, `error_context` and no
records. The same bytes, profile and arguments give the same result.

### Delimited container

- A file over 50 MiB refuses.
- The bytes decode in the declared encoding with no fallback. A byte that does not
  decode, or `utf-16` without a BOM, refuses with `csv_parse_invalid`
  (`failure` `decode`, `offset`).
- A NUL character anywhere in the decoded text, preamble included, refuses with
  `csv_parse_invalid` (`failure` `nul_character`): no stored text can hold one. The
  context names its `row` and `column_position`, and below the header the `column`'s
  header text. A UTF-16 file's NUL bytes are not NUL characters.
- Lines split at `\r\n`, `\r` and `\n`. A line over 131,072 characters refuses, and so
  does any row of more than 4,096 fields, preamble rows included.
- The header is the one row whose trimmed cells equal `header.find`, so a preamble
  that grows still matches. Rows above it are the preamble: counted, never read. When
  a row below the header and its units row matches too, one header cannot tell the
  file's tables apart, and
  `layout_header_repeated` names the rows: `rows`, the first 20, one-based, and
  `row_count`. A row that starts with those cells and has more does not match. When no
  row matches but one does that, `layout_header_cell_unnamed` names its first extra cell;
  otherwise `layout_header_not_found`. The header row then tokenizes like a data row, or
  refuses as one.
- With `row_below_header`, the row after the header is the units row.
- A data row that does not tokenize refuses with `csv_parse_invalid` (`tokenize`). A
  quoted field that spans lines refuses (`line_break_in_field`), so a row is one line.
  A row whose cells are all blank is a blank row. Any other row has exactly the header's
  field count or refuses (`field_count`).

### Workbook container

A workbook is an xlsx file, read by python-calamine from parts the standard library has
read first. An upload reaches it only as an `.xlsx` name under a `workbook` profile,
after its ZIP signature is checked. A `delimited` profile reads only `.csv`, `.tsv` and
`.txt` names, and `.xls`, `.xlsm` and `.xlsb` are refused by name
(`source-interpretation.md`, "Profiled table adapter").

- Every list the reader builds from the workbook is counted as it grows, and every area it
  walks is checked before the walk. Past a bound the file refuses with
  `layout_bound_exceeded`, whose `bound` names it:

  | Bound | Limit |
  | --- | --- |
  | `bytes` | a file of 50 MiB |
  | `directory_bytes` | a central directory of 1 MiB, from the end record the ZIP reader takes |
  | `members` | 1,024 parts |
  | `member_bytes`, `read_bytes` | 96 MiB inflated from one part, 128 MiB from all the parts one read or one survey opens, counting the bytes inflated, not those declared; once it is spent no further part is inflated |
  | `depth` | 256 nested elements in a part |
  | `sheets`, `relationships`, `defined_names` | 1,024 sheets, 4,096 relationships, 65,536 defined names |
  | `number_formats`, `styles` | 65,536 number formats, 65,536 cell styles |
  | `format_chars` | 4 Mi characters of number formats, counting a format once for each cell style that uses it, as calamine reads it |
  | `shared_strings` | 4,000,000 shared strings |
  | `shared_text` | 64 Mi characters of shared strings copied into the sheet's cells, counting each copy |
  | `rows`, `cell_elements` | 1,048,576 rows, 4,000,000 cells in the sheet's XML |
  | `cells` | 4,000,000: the sheet's rows from row 1 to its last cell, times its columns from A to its last cell, or to the header's width when that is wider |
  | `survey_cells` | 16,000,000: the sum of that area over the sheets one survey reads |
  | `columns` | a cell past column 4,096 |
  | `merges`, `column_spans` | 10,000 merged ranges, 16,384 column spans |
  | `merged_cells` | 4,000,000 cells filled by group-label merges in two-row header search |

- Only `[Content_Types].xml`, `_rels/.rels`, `xl/workbook.xml`, its relationships,
  the styles part its relationships name (else `xl/styles.xml`), `xl/sharedStrings.xml`
  and the sheet's own part are read. Each is parsed as XML with a DTD or entity
  declaration refused, so no entity is expanded, and copied into the archive
  calamine reads, the styles part as `xl/styles.xml`. A part read twice refuses
  (`member_duplicate`). No other part is opened. Every bound is
  checked before calamine opens the archive, except `merged_cells` and a header wider than
  the sheet, which are checked before the header search. `cells` is checked again on the
  range calamine reports, before its rows are taken.
- A file that is not a ZIP archive or is a ZIP64 one, a needed part that is missing,
  repeated (names compare ignoring case) or encrypted, XML that is not well formed or is
  in an encoding expat cannot read, a DTD, an element calamine would place differently
  from the scan, a cell reference or number attribute that is not one, a sheet that
  names no part, or a sheet calamine cannot read refuses with `layout_workbook_invalid`; its `failure` is `zip`, `zip64`,
  `member_missing`, `member_duplicate`, `encrypted`, `xml`, `dtd`, `structure`,
  `reference`, `attribute`, `sheet_part` or `calamine`.
- A worksheet whose name is empty or over 31 characters, which no layout can name,
  refuses with `layout_workbook_invalid` (`failure` `sheet_name`). The survey lists it as
  unread with that refusal. The proposer drafts from another sheet when it can, or returns
  the sheet-name refusal when no sheet can be drafted.
- A text cell anywhere in the sheet that holds a NUL character once calamine decodes it,
  as Excel's `_x0000_` escape does, refuses with `layout_workbook_invalid` (`failure`
  `nul_character`) naming the cell: no stored text can hold one. The refusal never
  repeats the cell's text.
- The sheet is the one whose name equals `sheet`. A hidden or very hidden sheet is read.
  No such sheet, or a chart or dialog sheet by that name, refuses with
  `layout_sheet_not_found`; the context lists up to 20 of the workbook's sheet names.
- The sheet's elements, and the shared strings, are matched by local name whatever their
  namespace, as calamine matches them. A cell is a `c` directly in a `row` directly in
  the one `sheetData`, and its value, formula or inline string is directly in the cell;
  any other placement refuses (`structure`), as does a shared string inside another.
  Every cell names its reference in `r`, in capitals, with a row from 1 (`reference`); a
  row, style, string index or column span is one to nine digits (`attribute`). The scan's
  extent covers every cell, empty or not, so it is never smaller than calamine's range.
- A cell's value is its last value, formula or inline string, as in calamine. Where
  calamine reads a number, a shared string index, a boolean or an error from the first
  run of text in `v`, a `v` holding a character reference, a comment, a CDATA section,
  an instruction or an element refuses (`structure`). Two number formats with one id
  refuse (`structure`), and a number format without a code leaves its built-in one.
- The 1904 epoch is set by a `workbookPr` that carries `date1904`; one without it, such
  as Excel's later extension, leaves the epoch as it was.
- The header is found by its text, never by a fixed range: the one sheet row whose
  trimmed cells, from any column, equal `header.find`, with no other cell of the row
  holding content. Rows above it are the preamble.
  With `header_rows` 2, that row holds group labels and the row below holds names. Each
  header cell is the group label and the name joined by ` / ` (space, slash, space), or
  whichever of the two is present. A merged group label covers every column of its merge
  span. `header.find` lists the combined cells, and every one is checked.
- When a row below the header rows and the units row holds the header alone too, from
  the same columns or not, `layout_header_repeated` names the rows as for a text report,
  with the `sheet`; a row that
  holds it beside other cells does not count. When no row holds the header alone but one
  holds it beside other cells, `layout_header_cell_unnamed` names the first of them. When
  no row holds it but a column holds it downward, the sheet is transposed and refuses
  with `layout_sheet_transposed`; otherwise, as for a text report,
  `layout_header_not_found`.
- With `in_header`, a unit is the combined cell's trailing bracket, else the group
  label's.
- A merged range that reaches a data row within the table's columns refuses with
  `layout_merged_data_cell`. Outside it, a merged range's value is its top-left cell's,
  and its other cells are blank.
- A units or data row with content outside the table's columns refuses with
  `layout_cell_outside_table`.
- Hidden rows and columns are read like any other.

### Cells

A workbook cell is read from its cached value only. A read cell, header and units cells
included, that holds a formula with no cached value refuses with
`layout_formula_uncached`: a formula last, or a `v` that is empty, blank or in an
inline string cell. A `str` formula's empty `v` is a cached empty text, a blank cell. An error value such as `#DIV/0!` or `#N/A` refuses with
`layout_cell_error`, except in an `unread` column, which keeps its text. A text cell is
read as a delimited cell is. A typed cell, as python-calamine types it from its value
and number format, is read by its column's kind:

- A value or analyte column takes a number, the stored double, not its display. A boolean, a date
  or a duration refuses with `layout_cell_type_mismatch`.
- A `timestamp` column takes a date and time, or a date at midnight, under the
  workbook's 1900 or 1904 epoch. It is a naive wall time placed in `timezone` like a
  text one. A number refuses with `layout_cell_type_mismatch`: its display is not read.
- An `elapsed` column takes a duration or a time of day as its length, or a number in
  the declared unit. An `elapsed_hms` column takes a duration or a time of day only.
- A cell's format is its own style, else its row's when the row sets `customFormat`,
  else its column's, as Excel shows it. A number in a time, value or analyte column whose
  format scales its display refuses with `layout_display_scaled`: a percent (built-in formats
  9 and 10, or a `%` outside quotes, escapes and brackets) or a trailing thousands comma
  (`0,`, `#,##0,"k"`). So does a number with no style of its own whose row or column
  format is a date or a duration, which calamine reads as the stored number. Other
  formats show the stored number and are read as stored.
- Calamine converts a number in a date or duration format, by the stricter of its
  custom and built-in format, and counts a style index it cannot read as style 0. Any
  such cell in the sheet whose number is not a date serial from 0 below 2,957,004, or
  a duration within 2,957,004 days either way, refuses with `non_finite_value` at the
  cell (`sheet`, `cell`, `value`, `rule`): the conversion would fail or give another
  value. Under the 1900 epoch serial 60, Excel's 29 February 1900, reads as 28 February.
- A typed cell in any other column is its raw text (`source-interpretation.md`, "Raw
  workbook text").

The rules below hold for both containers.

- A text cell is missing when, trimmed and case-folded, it is one of `read_cell`'s
  markers or a declared one. This holds for every read cell. A typed cell is never
  missing, and a typed number is read as stored whatever `decimal` says.
- A value or analyte text cell is read by `read_cell`. Under decimal `,`, a cell
  containing `.` is not a number, and `,` becomes `.` before reading. A non-finite number refuses with
  `non_finite_value`, anything else unread with `value_not_numeric`. Only a samples
  target's analyte text cell may state a bound (see "Samples"); a table target's
  `<0.1` is `value_not_numeric`.
- An `elapsed` cell is a number read the same way, times its unit in hours, or
  `time_not_numeric`; hours that are not finite refuse with `non_finite_value`. An
  `elapsed_hms` cell is `h:mm:ss` with an optional `.` fraction, minutes and seconds
  below 60 and finite hours, or `layout_elapsed_hms_invalid`. An elapsed cell's `field`
  is `time_hours`.
- A `timestamp` cell matches its declared format or refuses with
  `timestamp_format_invalid`, as does a date that does not exist, an AM/PM hour outside
  1 to 12, an invalid offset or an instant outside the dates a datetime holds. A numeric
  date in an `iso8601` column refuses with `timestamp_locale_ambiguous`. An offset or `Z`
  keeps its instant. A naive wall time is placed in `timezone` by `place_timestamp`;
  with no `timezone` it refuses with `timestamp_timezone_required`, and a nonexistent or
  ambiguous local time refuses with `strict_timestamp`'s codes.
- A column that writes its times in two encodings refuses at the first cell that does
  not fit the declared one.

### Rows

- An `identifier` column holds one trimmed value across all data rows, missing cells
  aside; a second value refuses with `layout_identifier_changed`.
- A row with a missing series key refuses with `layout_series_key_missing`. With
  `select`, a row of another series is excluded: counted, not read; when no row is
  selected, the result has no records. Only the series key, `identifier` and `unread_rows`
  cells of an excluded row, or of a row whose key is blank or a missing marker, are read:
  a workbook's error value, formula with no cached value or scaled number in its other
  cells refuses only a reading that selects its series, and a missing key refuses whatever
  the row's other cells hold.
  Without `select`, every cell of every row is read, and a second key refuses with
  `layout_several_series`.
- Every read row of a long table has a tag, or refuses with `layout_tag_missing`.
- Every time cell of a read row is read, whether or not its values are missing; under
  series labels, every time cell of the selected series. A wide table keeps one clock per
  time column; a long table one per time column and tag. A
  time earlier than the last on its clock refuses with `clock_restart`, naming the
  earlier row. An equal time does not. Instants compare to the microsecond.
- A reading, including an unavailable reading, whose time cell is missing refuses with
  `time_missing`.
- A second value of one channel at the same instant refuses with `duplicate_timestamp`
  at its value cell, naming the channel, the instant and the earlier row. A repeated
  relative time is read.
- More than 2,000,000 records refuse.

### Listing series

`list_series(data, profile, read)` returns, for a profile with a `series_key` column, series
labels or blocks and no `select`, each series in file order with its row count. Unread
rows count toward none. A read block counts its data rows that hold a non-blank cell,
so a line of blank cells in it counts toward none. A series key counts the data rows that
name it; a label counts the data rows
in which any of its value columns holds content, an error value included, so every declared
label is listed, with a count of 0 when its columns are empty. It runs the executor's container rules and its identifier and series key checks
over every row, so it refuses as the executor would, with the same code and context, and
parses no time or value cell. A workbook's error value, formula with no cached value or
scaled number refuses only in a cell an execution selecting a series in `read` would read:
under series labels, not in the time and value columns no label in `read` reads; under a
series key, not in a row whose key is not in `read`, its key, identifier and `unread_rows`
cells aside.
The series listing route names no series; a split names the series its rows name.

### Records

Each non-blank value cell produces one `RawRecord`. A value cell that is empty or
contains only whitespace produces no reading. Row accounting counts rows independently
of which value cells produce readings.

- `row_index` is the zero-based physical line, preamble included, or in a workbook the
  zero-based sheet row. A refusal's `row` is the same line or sheet row, one-based.
- `column_name` is the header text, or in a long table the tag.
- `column_position` and `time_column_position` are header positions.
- `time_raw` and `value_raw` are the cells as written, or a typed workbook cell's raw
  text.
- A non-blank missing marker produces an unavailable reading with null `value_numeric`.
  The condition is `nan` for `nan` or `-nan` after trimming and case folding, and
  `invalid_lexical` for every other marker.
- `unit_raw` comes from the header's trailing bracket, from the units-row cell without
  one enclosing bracket pair, or from the unit column. It is null when blank or a
  missing marker, and holds at most 50 characters.
- `channel_descriptor` holds `header`, `tag` (long tables) and `unit`, and in a
  workbook `sheet` and `column`, the column's letters.
- An elapsed record is `source_relative` with its `time_hours`. With a declared origin,
  its `ts_utc` is projected and `time_source` is `projected`; hours that place it past
  the dates a datetime holds refuse with `time_not_numeric` at the time cell.
- A timestamp record is `absolute_utc` with `ts_utc`, `timestamp_timezone` and
  `source_offset`. Its `time_hours` is measured from `elapsed_origin`: the declared
  origin, otherwise the earliest instant.

`metadata.accounting` holds `preamble_rows`, `header_row` and `units_row` (one-based),
`rows_read`, `rows_excluded`, `rows_unread`, `blank_rows`, `unread_row_numbers` (the
one-based rows `unread_rows` leaves unread, in file order, which a preview shows in place),
`unread_sample` (the first of those rows, each with its row and its cells as an
inspection's sample shows a row, a workbook's numbers written with the profile's `decimal`,
each cell cut to 200 characters; at most 100 rows, as many as `unread_rows` may list texts,
and it ends before the first row that would take its cells, counting one character more
for each, past 4,096 × 201, so one row of the widest table always fits) and
`records_per_channel`. The preamble, the header's rows, the units row, and the rows
read, excluded, unread and blank sum to `total_rows`, a workbook's sheet rows from row 1 to
its last with content. Under blocks, `preamble_rows` counts the read block's marker line
and its rows above the header, and `rows_outside_block` the lines outside the read block,
blank lines and other blocks included; they and the rest sum to `total_rows`. A
workbook's accounting
also holds `sheet`, `sheet_hidden`, `date_epoch` (`1900` or `1904`), `header_rows`, and
`hidden_rows` and `hidden_columns`, the hidden data rows and table columns.

### Layout fingerprint

A successful result's `metadata.layout_signature` is the readable signature of the
table the profile found. `app.core.layout_profile.fingerprint_layout(signature)`
returns `layout-v<version>:` followed by the SHA-256 of the signature's canonical JSON
(`ARTIFACT_V1`). Signature version 1 holds:

- `container`: a delimited file's `kind`, `encoding` and `delimiter`, or a workbook's
  `kind` and `header_rows`;
- `header`: the header cells, as `header.find` or the read block's `header` names them,
  in order with repeats;
- `units`: the units row's cells trimmed, or null when the profile reads no units row;
- `groups`: a two-row header's group label over each header cell, a merged label
  repeated over its span, or null for a one-row header. The joined `header` text alone
  does not say which row holds a unit an `in_header` channel reads, so two workbooks that
  split one joined header differently have different fingerprints.

It leaves out every value, date and preamble cell, the row the header stands at, the
column it starts at, the sheet that holds it, and the profile's cell, row and time
rules, `unread_rows` and the blocks' markers among them. Two files of one layout that differ only in those share
a fingerprint. A change to what the signature holds is a new version. Ingestion stores a
source's signature and fingerprint (`source-interpretation.md`, "Profiled table
adapter"), a source profile revision stores its example's, and matching a file to reviewed
layouts compares them (`source-profiles.md`, "Matching a file to a profile"). Matching and
adapting a reviewed layout to another set of columns are pure functions of the bytes and
the layouts (`app.core.layout_profile.matching`, `app.core.layout_profile.adaptation`). A
layout with blocks matches only exactly; it is not adapted to another set of columns.

### Samples

`read_samples(data, profile, *, timezone, censored=True)` reads a `samples` profile into
one `ParsedAssayRow` per non-missing analyte cell, or raises the first refusal. The
container, the cells, the unread rows, the identifier and the series key are read as
above. The clock rules and `duplicate_timestamp` do not apply: samples come in any order.

- Each analyte column's unit is the file's (the header's trailing bracket, or the
  units-row cell, as for `unit_raw`) or the profile's `unit`. When both are present and
  differ as written, `layout_unit_conflict` names the header or units-row cell (`field`
  `unit`, with `metric` and `declared_unit`). When neither is, `layout_unit_missing`
  names the header cell (`field` `header`) or the units-row cell (`field` `unit`),
  with `metric`. Both refuse before any row is read. No unit is inferred.
- Every read row has a sample code, or refuses with `layout_sample_code_missing`. The
  trimmed code holds at most 100 characters, the width of a sample's code.
- Every read row's time cell is read. A value cell whose time cell is missing refuses
  with `time_missing`.
- A samples profile can map one column each to `aliquot`, `injection`, and `repeat`.
  The values apply to all of the row's analyte cells and use the assay CSV repeat rules.
- More than 2,000,000 assay rows refuse (`bound` `records`).
- An analyte text cell whose first character after whitespace is `<` or `≤` states a
  reporting bound the true value is below, and `>` or `≥` one it is above. The text
  after the sign is read as any analyte cell is, under the declared `decimal`, and the
  row carries `censoring` `left` or `right`. Any other leading character, a second sign
  (`<<1`, `<=5`) or nothing after the sign is `value_not_numeric`; a bound that is not
  finite is `non_finite_value`. A typed number never states a bound.

A row's `row_number` is its one-based physical line or sheet row, `sample_code` the
trimmed code, `analyte` the column's metric, `unit` the unit above and `source_field`
the header text. A timestamp gives `sample_ts_utc`, `sample_ts_raw`, `timestamp_timezone` and
`source_offset`; an elapsed time gives `sample_time_hours`. The assay pipeline then
refuses duplicate repeat identities, and a sample whose fields disagree across its
rows, as it does a plain assay CSV.

### Refusals

A cell refusal's context holds `row`, `row_index`, `column`, `column_position`,
`field`, `value` (the source text, at most 200 characters), `rule` (what the value
broke, worded to follow it) and the rule's own fields. In a workbook it also holds
`sheet` and `cell`, the reference with its sheet (`'Vessel 1'!C24`, a quote in the name
doubled), and so does a refusal that names a sheet cell outside the table. A bound
refusal's context holds `bound`, `limit` and `found`.

| Code | Rule |
| --- | --- |
| `csv_parse_invalid` | Decode, a NUL character, tokenize, a line break in a field, a field count |
| `value_not_numeric`, `non_finite_value` | A value cell |
| `time_not_numeric`, `time_missing`, `clock_restart` | A time cell |
| `duplicate_timestamp` | One channel, one instant, two values |
| `timestamp_*` | `strict_timestamp`'s codes for a timestamp cell |
| `layout_profile_invalid` | The profile is not grammar 1 |
| `layout_bound_exceeded` | `bound` `bytes`, `line_chars`, `columns`, `records` or `sample_code_chars`, or a workbook bound in the table under "Workbook container" |
| `layout_header_not_found`, `layout_header_cell_unnamed`, `layout_header_repeated` | The header row |
| `layout_workbook_invalid` | The file is not an xlsx workbook that can be read |
| `layout_container_mismatch`, `layout_workbook_profile_required`, `layout_workbook_format_unsupported` | The upload's name, refused before anything is stored |
| `layout_sheet_not_found`, `layout_sheet_transposed` | The declared sheet |
| `layout_merged_data_cell`, `layout_cell_outside_table` | The table's cells in a sheet |
| `layout_formula_uncached`, `layout_cell_error` | A workbook cell's cached value |
| `layout_cell_type_mismatch`, `layout_display_scaled` | A typed workbook cell |
| `layout_elapsed_hms_invalid` | An `elapsed_hms` cell |
| `layout_identifier_changed` | An identifier column |
| `layout_series_key_missing`, `layout_several_series` | The series key; `layout_several_series` also series labels and read blocks |
| `layout_tag_missing` | A long table |
| `layout_unread_text_absent` | A text `unread_rows` lists that no data row holds |
| `layout_block_undeclared`, `layout_block_absent`, `layout_block_repeated` | A line in no declared block, a declared block the file lacks, a read block marked twice |
| `layout_sample_code_missing` | A samples row with no sample code |
| `unknown_withdrawal_kind` | A samples row with an unknown kind label |
| `sample_storage_invalid` | A samples row with an invalid storage condition |
| `sample_volume_invalid` | A samples row with a volume at or below zero or outside the numeric range |
| `layout_unit_missing`, `layout_unit_conflict` | A samples analyte column's unit; `layout_unit_conflict` also a channel's unit against its channel rule (`source-profiles.md`) |

Where the plain CSV parser keeps the same rule, it uses the same code. In a file with no
preamble or blank lines both count the header's line as row 1. The plain parser numbers
a data row as a spreadsheet does, its data-row index plus 2, and skips the blank lines
pandas skips; the executor counts every physical line, preamble and blank lines
included.

## Proposer

`propose(data)` drafts a grammar 1 profile from a delimited export's bytes, and
`propose_workbook(data, survey)` from one table of a `.xlsx`. A `Proposal` holds the settled fields by path (`container.encoding`, `columns.3`,
`series`, the paths `profile_fields` gives a profile), the cells behind each, and the
questions the bytes leave open. A field the cells cannot support is left to a question,
never filled: a draft may be wrong only where it asks.

The bytes settle:

- The encoding: a UTF-8 or UTF-16 BOM, then strict UTF-8, then `cp1252`, then `latin-1`.
- The delimiter: the one whose most common field count above 1 covers the most of the
  first 2,000 lines.
- The header: the row of that width above the first data row that starts a run of four
  with at least three data rows. A data row has that width and at least a third of its
  cells numbers or times. A units
  row is a header-width row whose cells are short non-values naming a time unit, under
  a row that is not one. A one-based `header_row` names the header instead; a blank row
  or one past the file is `layout_header_row_out_of_range`.
- The decimal separator, each time column's encoding, wide or long, and `units`. A
  table is long only when its cells confirm it: one text column named as a tag
  (`Parameter`, `Channel`, …) whose values change sits beside the only number column,
  named as a value (`Value`, `Wert`, …) with no unit in its header, and any unit is in a
  `Unit` column, which keeps that role when it never changes. A header name alone never
  settles a role or keeps a column out of a question.
- A column that is not numbers is `unread`: `comment` by its header name, else `text`.

`survey_workbook(data, first)` lists a workbook's sheets, reading the one `first` names
before the others. A worksheet a bound or a refusal keeps from being read is `unreadable`,
with its refusal. A sheet is `unlikely` to hold run
data by a name word (readme, notes, description, calibration, settings, info, about,
instructions, legend), when it is empty, or when it has at most 40 rows, no table with
times, and twice as many text cells as values; position never decides it. A candidate
table is a header starting within a sheet's first 60 rows: two rows when its top row
merges a label across columns or down a row over a row of names, one row otherwise, an
optional units row, and at least four rows of readings below unless the sheet ends
first, the first and three of the first four reading as data. Its columns are the
header's, widened to every cell of its rows of readings; the readings end at a row that
reads as a header, or that holds cells beside the columns and no readings within them.
The executor still reads the rows below that end; of the draft, only the `unread_rows`
question looks at them. A row of names over a second row of names that is not a units
row gives both a two-row and a one-row candidate. A sheet's main table is its candidate
with times and the most rows of readings, else its first. Sheets whose main tables share
one header and units row form a group, one layout whose profile names one sheet. The
draft is from the main table of the first likely sheet with times, else of the first
likely sheet; `sheet` and `header_row` choose another. Typed numbers never decide the
decimal separator, and a column of typed durations reads as `elapsed_hms`.

Each question has an `id` (`q1`, `q2`, … in the order below), a `kind`, its `columns`,
its `options` and the `evidence` cells. Columns that raise the same kind share one
question.

| Kind | Asked when |
| --- | --- |
| `table` | Another candidate on the drafted sheet reads times or shares its first row of readings, or a likely sheet outside its group has a main table with times; never when the person named the header row, and only the sheet's own when they named the sheet |
| `decimal` | A file writes both `,` and `.` numbers, or every fraction has three digits |
| `time_encoding` | A time column's cells fit no one encoding or hold no number of hours, `h:mm:ss` under 24 hours could be a time of day, or numbers sit under a date header |
| `date_order` | Day-first and month-first both read every cell |
| `elapsed_unit` | An elapsed column's header and units cell name no unit, or two |
| `time_column` | A value column could follow several time columns, timestamp and elapsed columns mix, a long table has several, or no column holds times; mixed columns also offer each elapsed, or each timestamp, column as the clock of the columns after it |
| `identifier` | A column holds one value in every row and neither a long table nor a shape question places it |
| `series` | A clock restarts, a column would split its repeated times into series, or a text column's few values change, whatever its header |
| `shape` | A column named like a tag, or any text beside one value column, does not settle a long table |
| `unread_rows` | A row holds a reading in a value column no question leaves open while its time cell is blank, or, when no such row is labelled, in a column every answer to an open `time_column` question reads as a value while each time column those answers give it is blank; and one column labels every such row, or every such row of the drafted table |

An option's `sets` are the fields its answer writes. An option with no `sets` names a
reading grammar 1 has no profile for: a date order no format writes, a time of day, a
series key of two columns, a long table whose unit is in the value header. A `table`
option names its `table`, a sheet and a one-based header row: the drafted table's sets
its container and header, and another's sets nothing, since only a new proposal drafts
from it. Series and
time encoding options carry `explains`, the clock breaks or cells the reading accounts
for. A series question offers each value of every column that removes all breaks; when
none does, it offers the pairs that do and each column alone, with the breaks each
explains. Its `none` reads the file as one series when no clock restarts, and has no
`sets` when one does. A replicate kind is never inferred.

An `unread_rows` question is asked when a row holds a reading in a value column that no
question leaves open while that column's time cell is blank. When those rows raise no
question, it is asked when a row holds a reading in a column that every answer to an open
`time_column` question reads as a value column, while each time column those answers give
it is blank in that row, as when a row is blank under both of two candidate clocks. The
draft then refuses the file with `time_missing` unless another answer keeps the row from
being read. A row a workbook holds past the drafted table is such a row only when it has
no time in any time column, each of its cells in those value columns is blank or a number,
and a later row past the table has a clock cell that reads as a time in its drafted
encoding. Every other clock cell past the table must also read as a time or count as
missing under the executor's markers unless, in at least one series column, its row has a
different key from every untimed row the question would offer. A series column can be
settled in the draft or offered by an open `series` question. Rows past the table are
asked about only when no trailing row holds a cell outside the table's columns, which the
executor refuses first, or an error or a formula with no cached value, and no other row
past the table holds a reading with a blank time.
Its `columns` holds the label column: the first whose
cell in every such row is a text that reads as no number or time and is the text the
executor compares (a typed workbook cell, such as a duration, is compared by its stored
text, not as it is shown, and an error cell by its error text), and that holds none of
those texts, compared the same way, in a row of the table with a time in any time column,
in another row past the drafted table with a cell outside that column and the unread
columns, or, when rows past the table are labelled, in a row above the drafted header,
which the executor reads when it finds the header earlier. Leaving the rows unread so
drops no reading the draft sees. When no column labels the rows past the table with the
table's own, the label column is sought for the table's own alone, and a row past the
table still refuses. Its `unread` option sets
`unread_rows` to that column and those texts; its `read` option keeps the rows and has no
`sets`. Its evidence is the label cells of the first five such rows. When no column labels
them so, no question is asked and the file refuses with `time_missing`. Such a row is
never drafted as an untimed sample.

`answer(proposal, answers)` returns the profile once every question is answered. An
answer is an option id; a `per_column` question also takes a mapping from each of its
columns to an option id.

| Code | Rule |
| --- | --- |
| `layout_not_tabular` | `reason` `nul` (not text), `no_delimiter` or `no_header` |
| `layout_header_row_out_of_range` | A `header_row` that is blank or past the file's or sheet's rows |
| `layout_sheet_not_found` | A `sheet` the workbook lacks, or a chart tab |
| `layout_answer_invalid` | A question unanswered, an unknown question or option, an option that is another table, a mapping that is not the question's columns, or a column left without a role |
| `layout_answer_unreadable` | The chosen option has no grammar 1 profile |

A proposal also refuses with the container's codes, and an answer whose fields are not
grammar 1 with `layout_profile_invalid`. `make proposer-score` scores the drafts and the
answers against the synthetic layouts' and the stress fixtures' answer profiles. A
workbook's draft is first moved to the answer's table as a person would: to another
sheet of the drafted sheet's group, or to a table the table question offers. A file
with an answer profile is `right`, drafted with no question, or `answered`, its answers
give the profile; anything else is `missed` and fails the command. `flagged` is a
refusal or question on a file grammar 1 cannot read.
