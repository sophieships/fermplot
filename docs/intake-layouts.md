# Intake Layouts

`scripts/synth_data/layouts.py` writes a generated run in the layouts other software
exports, among them several vessels side by side with each vessel's name inside its column
names. `scripts/synth_data/block_layouts.py` writes several vessels stacked in one
semicolon file, each in a block below its own marker line, in the structure of a
multi-vessel bioreactor controller's export: 41 columns, lines of blank cells inside
blocks, elapsed time in days and an inoculation time that is blank or constant on many
rows. `scripts/synth_data/workbook_layouts.py` writes the xlsx workbooks engineers keep: a
title block, a two-row merged header, typed dates, typed durations, a sheet per run and a
formula column with cached values. `render(runs, layout)` returns the file, and
`answers(runs, layout)` returns, for each run in it, the grammar 1 layout profile that reads
it back. `tests/test_synth_layouts.py` runs every layout over the preview corpus through the
layout-profile executor. It compares the reading with the run's own values, units and times
through an answer key per layout that is declared apart from the writers: the elapsed unit's
hours, the unit spellings, and which columns hold readings and which hold setpoints.

`make intake-public-set` downloads the public third-party files that
`scripts/intake_public_set.jsonl` lists into `backend/generated-data/intake-public-set/`,
refuses any whose size or SHA-256 differs from the ledger, and reports per file what the
plain CSV parser and the layout proposer do. For each sheet of the ledger's workbooks it
reports what the workbook reader does under the fermPlot profile that
`scripts/intake_public_workbooks.jsonl` names in `scripts/intake_public_profiles/`. A sheet
of several vessels has one entry per vessel, each under a profile that selects its series. It
never runs in CI.
