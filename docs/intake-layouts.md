# Intake Layouts

`scripts/synth_data/layouts.py` writes a generated run in layouts that other software
exports. One layout puts several vessels side by side, with each vessel's name in its
column names.

`scripts/synth_data/block_layouts.py` puts several vessels in one semicolon-delimited
file, one block below each vessel's marker line. It uses the layout of a multi-vessel
bioreactor controller export. The file has 41 columns, rows of blank cells within
blocks, and elapsed time in days. On many rows the inoculation time is blank or constant.

`scripts/synth_data/workbook_layouts.py` writes the xlsx workbooks that engineers keep.
A workbook has a title block, a two-row merged header, typed dates, and typed durations.
It also has a sheet per run and a formula column with cached values.
`render(runs, layout)` returns the file. For each run in the file, `answers(runs, layout)`
returns the grammar 1 layout profile that reads the run back.

`tests/test_synth_layouts.py` runs every layout over the preview corpus through the
layout-profile executor. The test compares what the executor reads with the run's own
values, units, and times. It uses an answer key for each layout, separate from the
writers. The key specifies the elapsed unit's hours and the unit spellings. It also
identifies the columns that hold readings and the columns that hold setpoints.

`make intake-public-set` downloads the public third-party files that
`scripts/intake_public_set.jsonl` lists into `backend/generated-data/intake-public-set/`.
It rejects any file whose size or SHA-256 differs from its entry in `scripts/intake_public_set.jsonl`. For each file it
reports what the plain CSV parser and the layout proposer do.

For each workbook sheet in the manifest, the command reports how the workbook reader
handles the sheet under its fermPlot profile. `scripts/intake_public_workbooks.jsonl`
names that profile in `scripts/intake_public_profiles/`. A sheet with several vessels
has one entry per vessel. Each entry uses a profile that selects its vessel's series.
CI never runs this command.

## Offline draft evaluation

Run `make proposer-score` for the deterministic proposer on the stress files, all
generated layouts, and a subsequent revision with a renamed channel. The report
counts one case per file and vessel. The proposer receives the example and any
previously approved layout. Generated pairs use the same layout with new readings
and a later start. Their second-export keys come from the twin run, the layout's
channel key, and the expected source positions. These pairs test repeat reads
within a layout family.

A choice of sheet, table, or answer drawn from the key
counts as answer-key assistance. Missing and unanswered drafts score zero for every
keyed dimension. A refusal scores a layout success only for an unsupported file.
The command exits nonzero if any layout case fails.

To evaluate a saved set of candidates, run `make proposer-score INPUTS=<new-directory>`.
Give the drafter only that directory. It contains the example files and a
`cases.jsonl` index with `file`, `vessel` and `previous`. For a first revision
`previous` is null. Otherwise it supplies the same prior approval the deterministic
proposer receives.

Number vessels from one in file order, by first appearance
for stacked rows, left to right for column groups and in tab order for sheets.
Return one JSON object per line with `file`, `vessel` and one of the following.

- `layout` holds a complete grammar 1 layout.
- `proposal` holds the proposer's fields, questions, and evidence. Supply the
  reviewer's choices in `answers`, keyed by question ID. Per-column answers map
  zero-based column numbers to option IDs.
- `refusal` holds a refusal code.

Optional `meanings` and `units` map source channel names to metric names and unit
symbols. Units default to the file's stated units. Set `assistance` to `unaided`,
`question-assisted`, or `answer-key-assisted` according to how the draft was made.
Supplying answers counts as at least question assistance. Run
`make proposer-score DRAFTS=<candidates.jsonl>` to evaluate the returned lines.
Duplicate or unknown file and vessel pairs are errors.

For pilot files, pass `LEDGER=<private.jsonl>` on both commands. Follow #55's
sharing terms and keep the ledger, exports, drafts, and report in private storage.

Use unique neutral example filenames. Each ledger row has `source`, `software`,
`version`, `file`, `vessel`, and the expected `layout` or JSON null for an
unsupported layout. Paths are relative to the ledger. The index uses each file's
basename.

The report groups cases by source, software, and version. The scorer
rejects identical bytes reused across groups or as both an example and a held-out
file. Optional fields are as follows.

- `sharing_terms`, `timezone`, and `previous` describe the case. A previous approval
  has a `key`, `layout`, and `fingerprint`.
- `meanings`, `units`, and `unread` give the expected channel mappings and one-based
  unread row numbers. A missing key is unscored. An empty list expects no unread rows.
- `held_out` names the second export. **Compatibility** requires an exact example
  layout, a matching fingerprint, and a successful read with the same channels
  and file units. A match alone cannot verify the intended source.
- `held_out_key` supplies the independent answer for **Second**. Without a key,
  Second is unscored. A keyed pair requires an exact example layout, a matching
  fingerprint, and a successful read of exactly the keyed observations, including
  the expected sheet and unread rows. You can list readings in any order. The
  scorer compares them by physical row and column.
- `corrections` records the reviewer's count of changes. Time to approval is the
  difference in seconds between `proposed_at` and `approved_at`, both ISO 8601
  timestamps with offsets. Omit measurements that were never collected.

For samples, the preview combines file units with units declared by the profile.
When the expected profile declares any analyte unit, Units, Compatibility, and
Second are unscored for that case. Layout, Meaning, and Unread remain eligible.

Record the intended selection independently of the proposal and reader. Set
`sheet` to the worksheet name or JSON null for a delimited file. Use one-based
physical row and column numbers from the start of the file or sheet, including
any preamble and leading blank columns. In both keys, `unread` lists the data
rows deliberately skipped by the `unread_rows` rule in file order. Exclude
blank rows, other series, and whole blocks declared in `blocks.unread`.

Each entry in `readings` identifies the value and time columns, the full source
header (or tag for a long table) and the stated unit (null if absent).
Supply the numeric value or null for a recorded missing time-series value.
Omit missing analyte cells in sample sheets because they produce no reading.

Give time in elapsed hours or as an ISO 8601 timestamp with an offset. Elapsed
times allow an absolute difference of 0.0000000001 hours for unit conversion.
Timestamps are compared as instants at microsecond precision. Supply at most
six fractional digits.
For example, this key selects C4 and C6 using times in B4 and B6.

```json
{
  "sheet": "A",
  "unread": [5],
  "readings": [
    {"row": 4, "column": 3, "time_column": 2, "channel": "Mass (g)", "unit": "g", "time": 0, "value": 3},
    {"row": 6, "column": 3, "time_column": 2, "channel": "Mass (g)", "unit": "g", "time": 1, "value": 4}
  ]
}
```
