# Layout Profile Contract

**Related contracts:** `docs/contracts/source-interpretation.md`,
`docs/contracts/run-data.md`

A layout profile declares the facts a delimited export cannot settle about itself.
`app.core.layout_profile` validates a profile, executes it over a file's bytes, and
drafts one from them for a person to review. An upload carries one in its
`layout_profile` field, and `app.core.profiled_table` reads a stored file under the
profile its source's interpretation holds (`source-interpretation.md`, "Profiled table
adapter"). A `samples` profile on an assay upload is read by `app.core.profiled_samples`
instead (`source-interpretation.md`, "Profiled samples adapter"). The executor reads
every cell of every declared column, or refuses the whole file with a code that names
the rule and a context that names the cell; it infers nothing. No model is called. The package imports nothing from `app.api`, `app.models`,
`app.db` or `app.services` (`backend/.importlinter`).

## Grammar version 1

The schema is closed and frozen. An unknown field, a value of the wrong JSON type
(`true` or `"1"` for a number) or a value outside its list refuses the profile with
`layout_profile_invalid`. Its context lists up to 20 problems, each with its location.

| Field | Values |
| --- | --- |
| `grammar_version` | `1` |
| `container` | `kind` `delimited`; `encoding` `utf-8` (a BOM is optional), `utf-16` (a BOM is required), `cp1252` or `latin-1`; `delimiter` `comma`, `semicolon`, `tab` or `pipe` |
| `header.find` | The ordered header cells: 1 to 4,096 of them, none with surrounding whitespace |
| `units` | `none`, `in_header` (a trailing `(…)` or `[…]` in the header cell) or `row_below_header` |
| `number` | `decimal` `.` or `,`; `missing`, extra missing markers added to `read_cell`'s set, none blank, padded or repeated ignoring case |
| `columns` | One role per header cell, in header order: `columns[i]` is the role of `header.find[i]` |
| `shape` | `wide` or `long` |
| `series` | Optional: `{"select": "<key>"}`, the one series a `series_key` column picks |
| `target` | `timeseries`, or `samples` for an assay upload ("Samples") |

Column roles:

- `time`, with `time` one of `{"kind": "timestamp", "format": …}`,
  `{"kind": "elapsed", "unit": "s" | "min" | "h" | "d"}` or `{"kind": "elapsed_hms"}`.
- `value`, with `time_column`: the zero-based position, in `columns`, of its time
  column. Side-by-side tables name their time columns; nothing is "nearest on the left".
- `identifier`, `series_key`, `tag` and `unit`.
- `unread`, with `reason` `text`, `comment` or `other`, for a column that cannot be
  read as numbers. A numeric channel nobody wants is a `value` column.
- `sample_code` and `analyte`, only under `target` `samples`. An `analyte` names its
  `metric` code (1 to 50 characters) and may declare its `unit` (1 to 50 characters),
  neither with surrounding whitespace.

Timestamp formats: `iso8601`, `dd.mm.yyyy hh:mm:ss`, `mm/dd/yyyy hh:mm:ss am/pm` and
`mm/dd/yyyy hh:mm`. `iso8601` is `strict_timestamp`'s ISO-8601 policy (`parse_iso`), the
plain CSV parser's. In the others, one or more spaces separate the date from the clock,
day, month and hour take one or two digits and minutes and seconds take two. Seconds may
carry a fraction of one to six digits after `.`. `am/pm` is a space and then `AM` or
`PM` in either case, with an hour from 1 to 12. `mm/dd/yyyy hh:mm` has no seconds and a
24-hour clock from 0 to 23. The declared format settles day-first against month-first.

A profile also refuses when:

- `columns` and `header.find` differ in length.
- No column is a time column, or a value column names a position that is not one.
- Time columns mix `timestamp` with `elapsed` or `elapsed_hms`, which share no zero.
- A blank header cell is not `unread`.
- More than one column is a `series_key`, or `series` is set without one.
- A `wide` profile has no value column, has a `tag` or `unit` column, or repeats a value
  column's header text.
- A `long` profile has other than one `tag` and one `value` column, more than one
  `unit` column, or `units` other than `none`.
- A `timeseries` profile has a `sample_code` or `analyte` column.
- A `samples` profile is not `wide`, has other than one time column and one
  `sample_code` column, has a `value`, `tag` or `unit` column, has no `analyte` column,
  or names one metric in two analyte columns.

`canonical_json` is the profile's full JSON-mode dump, defaults included, with sorted
keys, no whitespace and non-ASCII kept (`UTF8_COMPACT`, the form the ambr250 options
use). Missing markers are stored sorted, so key order, marker order and a spelled-out
default do not change it. `profile_digest` is the SHA-256 hex digest of its UTF-8 bytes.

## Executor

`execute(data, profile, *, timezone, origin_ts_utc=None, origin_kind=None)` returns a
`ParseResult`. A refusal has `success` false, `error_code`, `error_context` and no
records. The same bytes, profile and arguments give the same result.

### Container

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
- The header is the first row whose trimmed cells equal `header.find`, so a preamble
  that grows still matches. Rows above it are the preamble: counted, never read. When no
  row matches but one starts with those cells and has more, `layout_header_cell_unnamed`
  names the first extra cell; otherwise `layout_header_not_found`. The header row then
  tokenizes like a data row, or refuses as one.
- With `row_below_header`, the row after the header is the units row.
- A data row that does not tokenize refuses with `csv_parse_invalid` (`tokenize`). A
  quoted field that spans lines refuses (`line_break_in_field`), so a row is one line.
  A row whose cells are all blank is a blank row. Any other row has exactly the header's
  field count or refuses (`field_count`).

### Cells

- A cell is missing when, trimmed and case-folded, it is one of `read_cell`'s markers or
  a declared one. This holds for every read cell.
- A value cell is read by `read_cell`. Under decimal `,`, a cell containing `.` is not a
  number, and `,` becomes `.` before reading. A non-finite number refuses with
  `non_finite_value`, anything else unread with `value_not_numeric`.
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
  selected, the result has no records. Without `select`, a second key refuses with
  `layout_several_series`.
- Every read row of a long table has a tag, or refuses with `layout_tag_missing`.
- Every time cell of a read row is read, whether or not its values are missing. A wide
  table keeps one clock per time column; a long table one per time column and tag. A
  time earlier than the last on its clock refuses with `clock_restart`, naming the
  earlier row. An equal time does not. Instants compare to the microsecond.
- A value cell whose time cell is missing refuses with `time_missing`.
- A second value of one channel at the same instant refuses with `duplicate_timestamp`
  at its value cell, naming the channel, the instant and the earlier row. A repeated
  relative time is read.
- More than 2,000,000 records refuse.

### Records

There is one `RawRecord` per non-missing value cell.

- `row_index` is the zero-based physical line, preamble included. A refusal's `row` is
  the same line, one-based.
- `column_name` is the header text, or in a long table the tag.
- `column_position` and `time_column_position` are header positions.
- `time_raw` and `value_raw` are the cells as written.
- `unit_raw` comes from the header's trailing bracket, from the units-row cell without
  one enclosing bracket pair, or from the unit column. It is null when blank or a
  missing marker, and holds at most 50 characters.
- `channel_descriptor` holds `header`, `tag` (long tables) and `unit`.
- An elapsed record is `source_relative` with its `time_hours`. With a declared origin,
  its `ts_utc` is projected and `time_source` is `projected`; hours that place it past
  the dates a datetime holds refuse with `time_not_numeric` at the time cell.
- A timestamp record is `absolute_utc` with `ts_utc`, `timestamp_timezone` and
  `source_offset`. Its `time_hours` is measured from `elapsed_origin`: the declared
  origin, otherwise the earliest instant.

`metadata.accounting` holds `preamble_rows`, `header_row` and `units_row` (one-based),
`rows_read`, `rows_excluded`, `blank_rows` and `records_per_channel`. The preamble, the
header, the units row, and the rows read, excluded and blank sum to `total_rows`.

### Samples

`read_samples(data, profile, *, timezone)` reads a `samples` profile into one
`ParsedAssayRow` per non-missing analyte cell, or raises the first refusal. The
container, the cells, the identifier and the series key are read as above. The clock
rules and `duplicate_timestamp` do not apply: samples come in any order.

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
- More than 2,000,000 assay rows refuse (`bound` `records`).

A row's `row_number` is its one-based physical line, `sample_code` the trimmed code,
`analyte` the column's metric, `unit` the unit above and `source_field` the header
text. A timestamp gives `sample_ts_utc`, `sample_ts_raw`, `timestamp_timezone` and
`source_offset`; an elapsed time gives `sample_time_hours`. The assay pipeline then
refuses a repeated sample and analyte, and a sample whose fields disagree across its
rows, as it does a plain assay CSV.

### Refusals

A cell refusal's context holds `row`, `row_index`, `column`, `column_position`,
`field`, `value` (the source text, at most 200 characters), `rule` (what the value
broke, worded to follow it) and the rule's own fields. A bound refusal's context holds
`bound`, `limit` and `found`.

| Code | Rule |
| --- | --- |
| `csv_parse_invalid` | Decode, a NUL character, tokenize, a line break in a field, a field count |
| `value_not_numeric`, `non_finite_value` | A value cell |
| `time_not_numeric`, `time_missing`, `clock_restart` | A time cell |
| `duplicate_timestamp` | One channel, one instant, two values |
| `timestamp_*` | `strict_timestamp`'s codes for a timestamp cell |
| `layout_profile_invalid` | The profile is not grammar 1 |
| `layout_bound_exceeded` | `bound` `bytes`, `line_chars`, `columns`, `records` or `sample_code_chars` |
| `layout_header_not_found`, `layout_header_cell_unnamed` | The header row |
| `layout_elapsed_hms_invalid` | An `elapsed_hms` cell |
| `layout_identifier_changed` | An identifier column |
| `layout_series_key_missing`, `layout_several_series` | The series key |
| `layout_tag_missing` | A long table |
| `layout_sample_code_missing` | A samples row with no sample code |
| `layout_unit_missing`, `layout_unit_conflict` | A samples analyte column's unit |

Where the plain CSV parser keeps the same rule, it uses the same code. In a file with no
preamble or blank lines both count the header's line as row 1. The plain parser numbers
a data row as a spreadsheet does, its data-row index plus 2, and skips the blank lines
pandas skips; the executor counts every physical line, preamble and blank lines
included.

## Proposer

`propose(data)` drafts a grammar 1 profile from a delimited export's bytes. Its
`Proposal` holds the settled fields by path (`container.encoding`, `columns.3`,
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
  a row that is not one.
- The decimal separator, each time column's encoding, wide or long, and `units`. A
  table is long only when its cells confirm it: one text column named as a tag
  (`Parameter`, `Channel`, …) whose values change sits beside the only number column,
  named as a value (`Value`, `Wert`, …) with no unit in its header, and any unit is in a
  `Unit` column, which keeps that role when it never changes. A header name alone never
  settles a role or keeps a column out of a question.
- A column that is not numbers is `unread`: `comment` by its header name, else `text`.

Each question has an `id` (`q1`, `q2`, … in the order below), a `kind`, its `columns`,
its `options` and the `evidence` cells. Columns that raise the same kind share one
question.

| Kind | Asked when |
| --- | --- |
| `decimal` | A file writes both `,` and `.` numbers, or every fraction has three digits |
| `time_encoding` | A time column's cells fit no one encoding or hold no number of hours, `h:mm:ss` under 24 hours could be a time of day, or numbers sit under a date header |
| `date_order` | Day-first and month-first both read every cell |
| `elapsed_unit` | An elapsed column's header and units cell name no unit, or two |
| `time_column` | A value column could follow several time columns, timestamp and elapsed columns mix, a long table has several, or no column holds times |
| `identifier` | A column holds one value in every row and neither a long table nor a shape question places it |
| `series` | A clock restarts, a column would split its repeated times into series, or a text column's few values change, whatever its header |
| `shape` | A column named like a tag, or any text beside one value column, does not settle a long table |

An option's `sets` are the fields its answer writes. An option with no `sets` names a
reading grammar 1 has no profile for: a date order no format writes, a time of day, a
series key of two columns, a long table whose unit is in the value header. Series and
time encoding options carry `explains`, the clock breaks or cells the reading accounts
for. A series question offers each value of every column that removes all breaks; when
none does, it offers the pairs that do and each column alone, with the breaks each
explains. Its `none` reads the file as one series when no clock restarts, and has no
`sets` when one does. A replicate kind is never inferred.

`answer(proposal, answers)` returns the profile once every question is answered. An
answer is an option id; a `per_column` question also takes a mapping from each of its
columns to an option id.

| Code | Rule |
| --- | --- |
| `layout_not_tabular` | `reason` `nul` (not text), `no_delimiter` or `no_header` |
| `layout_answer_invalid` | A question unanswered, an unknown question or option, a mapping that is not the question's columns, or a column left without a role |
| `layout_answer_unreadable` | The chosen option has no grammar 1 profile |

A proposal also refuses with the container's codes, and an answer whose fields are not
grammar 1 with `layout_profile_invalid`. `make proposer-score` scores the drafts and the
answers against the synthetic layouts' and the stress fixtures' answer profiles. A file
with an answer profile is `right`, drafted with no question, or `answered`, its answers
give the profile; anything else is `missed` and fails the command. `flagged` is a
refusal or question on a file grammar 1 cannot read.
