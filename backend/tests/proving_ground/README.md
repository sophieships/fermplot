# Proving ground

Run `make proving-ground-import` from the repository root, optionally with
`LAB=yeast`. Each generated folder in `backend/generated-data/proving-ground`
holds the recipe, the files to hand to the scientist, and three private records.

- `process.json` holds the clean simulator trajectory at 15-minute intervals,
  all draws and events. The synthetic organism models already account for gas,
  evaporation, feed, sampling and inventory. Flask data use the microbial
  reactor model with feed deferred past harvest, as a batch approximation.
- `truth.json` holds numeric harvest answers before instrument rounding, absolute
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
the same model. Each answer requests a harvest value per vessel. A target's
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

## Run a browser trial

With the Compose test database available, run `make proving-ground` or
`make proving-ground LAB=screen`. This regenerates the selected labs, resets
the checkout's guarded test database, migrates, seeds the standard catalog and
opens a fresh signed-in Chromium context per empty workspace. The worker,
application and browser run only for this command.

Open `backend/generated-data/proving-ground/scoreboard.html`. The adjacent
`scoreboard.json` contains the same trials. Each lab keeps its `attempt.json`,
screen text and PNGs. Rerunning replaces the selected results and the combined
scoreboard. A blocked experiment is a result. Setup and programming errors
fail the command.

The scripted driver uses the reviewed layout and Cedex controls, reads final
values shown in previews and tries to split a vessel series into runs.
If a title masks every metric, the driver tries the next header row. When
previews hit the query limit, it records the screen, honors the server's
retry interval and clicks Retry. The 24-vessel trial can take several minutes.
The scorer checks completed imports against PostgreSQL by source file,
vessel, row, mapped metric, time, source unit and value. It checks assay
sample IDs too. An unexplained discrepancy takes precedence over a wrong
answer, then a blocked or incomplete attempt. A finish requires the requested
values, units, expected omissions and completed imports. Reader results
stay separate so a refusal in the default proposal does not veto an agent's
successful correction.

## Plug in another driver

Use `make proving-ground DRIVER=path/to/driver.mjs`. Supply a trusted local ES
module with the default export below. The runner gives it a signed-in Playwright
page and copies of the input files in a separate temporary folder. Pass only
the brief, browser access and those copies to a model. The adapter runs as
local code with the test process's permissions.

```js
export default async function drive({ story, files, job, address }, page, capture) {
  await page.goto(address + '/upload');
  await capture('Opened Upload');
  // Return only values observed in the application.
  return {
    answers: [{ vessel: 'V01', metric: 'Ethanol', value: 3.25, unit: 'g/L' }],
    questions: ['Which clock?'],
    left_out: [{ file: 'data.csv', at: '8', reason: 'missing time' }],
    stuck: 'The time column has no selectable clock'
  };
}
```

Use the source metric label without the unit or worksheet title, one answer
per vessel and metric. Record questions as asked and use the omission reasons
in [the manifest](manifest.py). Set `stuck` to `null` on completion. Capture a
screen at each obstacle before navigating away. The runner saves the last
screen automatically.
