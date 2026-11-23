# ADR-0004: fermPlot stores the readings of each channel together in one row, and applies curations when it reads them

## Problem

fermPlot stored each reading three times, as one database row in each layer. One reading
used about 2,316 bytes in the database and about 10 bytes in the uploaded file
(`docs/performance/same-dataset-baseline.md`). Alpha, the test deployment of the team,
held 4.75 million readings in the curated layer
(`docs/evidence/2026-10-24-architecture-assessment.md`).

No reader needed the raw rows. fermPlot keeps each uploaded file unchanged, and a
reprocess reads the file again. To show one series, fermPlot joined the rows of two
layers to get the value condition and the unit evidence. Each reader asks for whole
channels. No plot, export or calculation selects readings by their value.

## Decision

- fermPlot stores the readings of one channel of a generation together in one row, the
  channel row. A channel with more than about 100,000 readings uses several rows.
- The channel row holds three lists of equal length. They give, for each reading, its
  elapsed time, its value in the standard unit of the metric, and its row in the file.
  The lists hold numbers only.
- The channel row also holds the quality and the value condition of each reading. It
  leaves each of the two empty when every reading is `good` or `finite`.
- The channel row holds the metric, the unit and the unit evidence of the channel one
  time. Thus a reader needs no other row to understand a value.
- fermPlot stores a quality mark or a changed number as an override for one reading. It
  applies the overrides each time it reads the channel. A deviation note and a metric
  change make no override.
- Plots, exports and response jobs read only the channel rows. The fermPlot server
  removes the readings that a plot must not show. It also thins a long series to the
  number of points that a chart needs.
- Ingestion also still writes one row for each reading in each layer. No plot, export or
  response job reads those rows. Issue #1990 removes them.
- Assay results stay one row each.

Rule: `docs/contracts/measurement-rw.md`, "Channel rows".

## Rejected options

- **Only one row for each reading in each of three tables.** This was the earlier
  decision. It used about 230 times the bytes of the file, and each read joined two
  layers.
- **Keep the three tables, with fewer indexes or with a database add-on that compresses
  rows (TimescaleDB).** Each reading still has three rows. The add-on helps reads of a
  time range across runs, and fermPlot reads by run and channel.
- **Store the readings in separate data files (Parquet).** A database backup would not
  include them, and a transaction would not cover them. The database could not check
  that they belong to the right workspace.
- **Remove and thin the readings inside the database.** The database must first split
  each channel row back into one row for each reading. That costs the time that the
  channel rows save.

## What would show it wrong

- A plot, an export or a calculation must select or sort readings by their value inside
  the database.
- In real instrument files, many readings are not `good`, not `finite` or not numbers.
  Then the channel row has the wrong form: it is small only when almost every reading
  is a `good` number.
- A read of a short time window in a long channel is slow. Then a long channel needs
  shorter rows.
- A reader of the channel rows gives an output that differs from the reference output
  that the tests keep for the same file.

## Cost to reverse

Medium. fermPlot keeps the uploaded files, so a reprocess of each source can write any
other storage form. Each reader and the code that applies curations must change.
