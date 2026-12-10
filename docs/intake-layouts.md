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
