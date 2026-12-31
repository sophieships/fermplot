# Proving ground

Run `make proving-ground-import` from the repository root, optionally with
`LAB=yeast`. Each generated lab folder under `backend/generated-data/proving-ground/trial-*`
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

An optional `[metrics]` table maps source labels without units to catalog
codes. Otherwise the runner looks up exact names and aliases. Supply a code
for ambiguous names. The runner keeps unknown columns in the comparison.
Set `report_mg_l` to a list of g/L columns to export in mg/L, as in the
E. coli workbook. The corresponding answers stay in g/L.

Choose controller or HPLC CSV, offline XLSX, Cedex TXT or event notes TXT.
The controller uses the reporting grid. All assay tables use actual draws.
Notes are context for the scientist. Apply faults per table with `faults`
(see [the manifest](manifest.py)). The screen and flask examples show how to
put multiple vessels in one table. Percent cells store fractions in Excel.
For each expected omission give the file, one-based row or cell and reason.
For a workbook prefix the position with `Results!` and use column letters
for transposed samples. Generation checks the positions against the actual
layout. Commit only the recipe.

Run the scorer tests with `make test-unit TEST_PATHS=tests/proving_ground UNIT_PYTEST_ARGS='-n 2'`.
The database test uses `make test-integration TEST_PATHS=tests/proving_ground/test_stored.py INTEGRATION_PYTEST_ARGS='-n 2'`.

## Run a browser trial

With the Compose test database available, run `make proving-ground` or
`make proving-ground LAB=screen`. The regular browser journey launcher
migrates the guarded test database, seeds the catalog with the lab units,
starts the worker and servers, and signs into one empty workspace per lab.
Chromium uses the upload forms and reads each requested metric's last row
from **View as table** on the imported run.

To test a running installation, set these environment variables and run
`make proving-ground LAB=ecoli`. Use a disposable installation with its
worker running. The browser writes real uploads. The runner skips database
reset, migration, seeding and server startup.

- `PROVING_URL` is the frontend origin.
- `PROVING_DATABASE_URL` is a PostgreSQL connection URL for reading that installation.
- `PROVING_WORKSPACE` is the slug of an empty workspace.
- `PROVING_EMAIL` and `PROVING_PASSWORD` sign into a JWT account belonging
  only to that workspace. Supply them through the environment, outside shell history.

Each invocation prints its own folder under `backend/generated-data/proving-ground`.
Open `scoreboard.html` or `scoreboard.json` there. The report includes the
runner commit and dirty flag, each lab's answers, questions, recoveries,
stops, screenshots, and stored evidence. A blocked lab is a result. Driver
failures, timeouts and invalid numbers are runner errors. The command fails
after reporting the remaining labs.

A finish requires a one-to-one vessel and run assignment, completed imports,
matching sample IDs, metric identities, canonical units, values, and elapsed
times. Readings withheld from analysis block a finish. Only fermPlot's row
accounting can establish an expected omission. The scorer checks harvest
values at full precision against the recipe tolerances. It separately
checks the visible run table against those stored values to half a unit in the fourth
significant digit. A clipped table or a nonnumeric result appears as
**Not shown**. The configured canonical unit determines how both the key
and its tolerance are expressed. An empty failed import followed by success
counts as friction. Unexpected workspace data or competing readings for the
same vessel, metric and time block a finish. Mark each intended additional
reading with `replicate = true` in the key. The default reader's initial proposal is scored separately
so a successful correction can still finish.

## Drive with a model

Run `make proving-ground LAB=yeast AGENT=path/to/executable` with a trusted
local model adapter. It runs in a temporary folder containing only the
lab's input files. It inherits PATH and uses the temporary folder as HOME.
The adapter is local code with the invoking user's permissions. Give the
model only the files, the brief and the browser observations below.

The adapter reads and writes one JSON object per line. The first input
contains `story`, `job`, `files` (basenames), `address`, `analytes` (test
codes to display labels), and `requested` (vessel, metric, unit, catalog
code and label). Each subsequent input contains the current `url`, visible
`text` and base64 viewport `png`. Reply to each observation with one action
and flush stdout. Write diagnostics to stderr.

```jsonl
{"action":"click","x":200,"y":160}
{"action":"upload","file":"Friday flasks.xlsx"}
{"action":"type","text":"Ethanol"}
{"action":"press","key":"Enter"}
{"action":"scroll","dy":500}
{"action":"capture","step":"Final ethanol in V01"}
{"action":"finish","result":{"answers":[{"vessel":"V01","metric":"Ethanol","value":"3.25","unit":"g/L"}],"questions":[],"friction":[],"stuck":"Could not open the second flask"}}
```

Capture each last row with the metric table open and each obstacle before
navigating away. Submit the displayed number as a string, preserve trailing
zeros, and use the requested metric name. Record questions as asked and
recoveries such as moving a header in `friction`. Set `stuck` to null on
completion. The runner captures the final screen automatically.

For a custom Playwright driver, use `make proving-ground DRIVER=path/to/driver.mjs`.
Export `default async function drive(brief, page, capture)` returning the
same result object. The signed-in page starts at Runs. The brief uses
absolute input paths. Call `await capture(step)` to record evidence.
