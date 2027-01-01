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
the same model. Answers default to harvest. Set `time` in hours for an earlier reading. A target's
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
migrates the guarded test database, installs the release's starter catalog,
starts the worker and servers, and signs into one empty workspace per lab.
All labs use the same starter approvals regardless of the selected recipes.
Chromium uses the upload forms and reads the requested or final row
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
driver, scope, runner commit and dirty flag, a row per lab with the total question count and
first stop across deliveries, and a table grouping those stops by cause.
Each delivery includes screen captures, visible text, answers and stored evidence.
Browser timeouts count as **stuck**. Driver failures and invalid numbers are
runner errors. The command fails after reporting the remaining labs.

**A finished grade means the readback checks passed.** The brief for scripted,
model and custom drivers can supply vessel assignments, metric codes and
input times from the answer key. The scripted driver selects metrics by code
and calculates derived answers from exported chart data. The scorer checks
the displayed inputs and submitted answer. Independent task completion,
such as creating an experiment or calculating a result in the app, needs
separate evidence.

The scripted driver records questions and responses in order. It uses the
brief, file headers and visible choices to resolve layouts and stops at an
ambiguous question. It reuses the run for each vessel. When a file extends
a previous export byte for byte, the upload page offers no replacement
action. The driver records the stop before importing duplicate readings.

A finish requires a one-to-one vessel and run assignment, completed imports,
matching sample IDs, metric identities, canonical units, values, and elapsed
times. Readings withheld from analysis block a finish. A finish also requires product
evidence for every expected omission. The scorer checks harvest
values at full precision against the recipe tolerances. It separately
checks the visible run table against the stored values rounded to the
precision shown, requiring at least three significant digits of accuracy.
When the catalog specifies pH, the key may omit that unit. A clipped table
or a nonnumeric result appears as **Not shown**. The configured canonical unit determines how both the key
and its tolerance are expressed. An empty failed import followed by success
counts as friction. Unexpected workspace data or competing readings for the
same vessel, metric and time block a finish. Mark each intended additional
reading with `replicate = true` in the key. The default reader's initial proposal is scored separately
so a successful correction can still finish.

## Score an independently generated lab

Run `make proving-ground PREPARED=path/to/lab`. The runner copies the recipe,
input files and key into a new trial. The generator owns its model settings
and instrument formats. The scorer validates the fields below without having
to run that generator or the default reader. A dash in the Reader column
means there was no separate proposal.

- The root `lab.toml` gives `story`, `job`, `duration_h`, and a `[files."name"]`
  entry with a `kind` for every input. An instrument may omit `columns`.
  Use `vessel` on a single-vessel file, or give each reading its vessel.
  Set `vessel_labels` to use custom names. Set `start` to an ISO timestamp
  with an offset when the experiment uses absolute clocks.
- Place the files in `files/` and an independent `truth.json` beside it.
  The key gives `readings` by filename, `answers`, and `left_out`. Each
  reading has a one-based `row` and `column`, `vessel`, `metric`, `unit`,
  `value`, and `time` in elapsed hours or ISO format. Include `sheet` on
  each reading of a multi-sheet workbook and `sample` for sample IDs.
  The key can set `start`, override it per vessel in `starts`, and map sample
  IDs to draw hours in `draws` even when an assay reports a later clock.
  Set `private_inputs = true` when input coordinates or answer times would
  give away the result. Submit the discovered times with the answers.
- Each answer has a `vessel`, `metric`, `unit`, `value` and absolute
  `tolerance`. A reading and its answer can share a catalog `code` when
  their labels differ. Use `label` to specify the metric's display name.
  Set `time` in hours for any row other than harvest. These fields can also
  be set on the recipe's answer. The key takes precedence.
- For a calculated result, include a plain-language `calculation` and
  `inputs`. The key supplies the independent full-precision result. Each
  input names a metric on the same vessel or gives a `vessel`, `metric`
  and optional `time`. A driver must capture the inputs on the corresponding
  run tables and submit the computed result within the stated tolerance.
  The scripted driver supports the sample calculations listed below.
- To require a question, set `answers` to an empty list and supply
  `questions` in the key. The scorer checks the questions actually asked,
  ignoring case and repeated whitespace. The brief omits expected questions.
- For several deliveries, use consecutive numbered folders, each with
  its own `files/` and `truth.json`. Put the jobs in order in `[[steps]]`
  in the root recipe. The browser signs in to the same workspace for each
  delivery. The runner scores each snapshot before the next upload.
  A new reading for the same vessel, metric and clock supersedes the earlier
  reading unless explicitly marked as a replicate. Use `withdrawn` for
  sample IDs removed from earlier deliveries. A question key can list rows
  by filename in `defer`. Those rows become active on the next delivery.
  Question briefs omit private file-to-vessel assignments.
- Each omission gives `file`, `at` and `reason`. Use a sheet prefix where
  applicable, for example `Raw!C5`, `Raw!F`, `Raw!9:12` or `Raw!A4:B6`.
  To name a file from a previous delivery, use `01/file.csv`.
  The scorer requires row accounting or a captured omission notice naming
  the file and location. The driver's own assertion is insufficient.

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

Capture each requested row with the metric table open and each obstacle before
navigating away. Submit the displayed number as a string, preserve trailing
zeros, and use the requested metric name. Record questions as asked and
recoveries such as moving a header in `friction`. Set `stuck` to null on
completion. For an earlier row, pass `time` in both the capture action and
the answer. The runner captures the final screen automatically.

For a custom Playwright driver, use `make proving-ground DRIVER=path/to/driver.mjs`.
Export `default async function drive(brief, page, capture)` returning the
same result object. The signed-in page starts at Runs. The brief uses
absolute input paths. Call `await capture(step, time)` to record evidence.

## Microbial tanks

Run with `LAB=induction`, `methanol`, `overflow`, `lysine`, `mycelium`, `enzyme`,
`chemostat` or `scaleup`. Each `style` selects a [site export](writers_microbial.py)
with its own layout and faults. The scale-up recipe gives vessel names and
capacities in seed order. Export templates are synthetic. Vendor documentation
informs the channel choices and export formats.

For each entry in `sample_jobs`, give an inclusive `window_h` in elapsed hours and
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
