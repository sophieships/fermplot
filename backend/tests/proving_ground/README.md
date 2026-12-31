# Proving ground

Run `make proving-ground-import` from the repository root, optionally with
`LAB=yeast`. Each generated folder in `backend/generated-data/proving-ground`
holds the recipe, the files to hand to the scientist, and three private records.

- `process.json` holds the clean simulator trajectory at 15-minute intervals,
  all draws and events. The synthetic organism models already account for gas,
  evaporation, feed, sampling and inventory. Flask data use the microbial
  reactor model with feed deferred past harvest, as a batch approximation.
- `truth.json` holds numeric answers before instrument rounding, absolute
  tolerances in the stated units, expected omissions and every expected reading
  at its source position. Time is elapsed hours or UTC. Cedex timestamps are
  measurement times. Sample IDs link them to the draw log.
- `imports.json` compares the actual reader output with those readings. It
  records refusals and questions, exercises every offered series when that is
  the only question, and maps the two named Cedex tests. Timeseries are scored
  by position, vessel, label, unit, clock and value. Look at unread columns for
  lost identifiers. Assay reads also check sample IDs. This checks parsing,
  before metric approval or storage.

## Add a lab

Copy a folder under `labs`, edit its `lab.toml` and run the target with the new
folder name. Use a fresh integer seed. Vessel V01 uses that seed, V02 the next,
and so on. Omit `feed_start_h` for batch. Use column names from a clean run of
the same model. By default each answer requests a harvest value per vessel. Its
metric plus its parenthesized unit must match a source column. Keep the job
specific enough to identify those values without seeing the key.

Choose controller or HPLC CSV, offline XLSX, Cedex TXT or event notes TXT.
The controller uses the reporting grid. All assay tables use actual draws.
Notes are context for the scientist. Apply faults per table with `faults`
(see [the manifest](manifest.py)). The screen and flask examples show how to
put multiple vessels in one table. Percent cells store fractions in Excel.
For each expected omission give the file, one-based row or cell and reason.
For a workbook prefix the position with `Results!` and use column letters
for transposed samples. Generation checks the positions against the actual
layout. Commit only the recipe.

Run focused checks with `make test-unit TEST_PATHS=tests/proving_ground UNIT_PYTEST_ARGS='-n 2'`.

## Microbial tanks

Run with `LAB=induction`, `methanol`, `overflow`, `lysine`, `mycelium`, `enzyme`,
`chemostat` or `scaleup`. Each `style` selects a [site export](writers_microbial.py)
with its own layout and faults. The scale-up recipe gives vessel names and
capacities in seed order. Export templates are synthetic. Vendor documentation
informs the channel choices and export formats.

For a sample calculation, give an inclusive `window_h` in elapsed hours and
`inputs` in simulator units. The key uses all draws in the window for `mean`
and `peak`. Endpoint methods use the natural log of the ratio per hour
(`log_slope`), the concentration change per hour (`productivity`), or the
concentration change divided by the decrease in the second input (`yield`).
The latter is an apparent concentration yield. Generation checks the answers
against the rounded readings.

The [small tank models](microbial.py) use synthetic yields for lysine and
mycelium batches and glucose-limited Monod growth for the chemostat. These
three track carbon and liquid volume with negligible evaporation and titrant
volume. The other tanks use the existing organism simulators. Balance checks
cover carbon and liquid, excluding nitrogen because the yeast simulator
tracks nitrogen demand without subtracting nitrogen in draws.
