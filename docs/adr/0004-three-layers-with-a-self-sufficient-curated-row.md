# ADR-0004: fermPlot stores each channel of a generation in one row, and applies curations when it reads that row

## Problem

fermPlot stored each reading three times, as one database row in each layer. One reading
used about 2,316 bytes in the database and about 10 bytes in the retained file
(`docs/performance/same-dataset-baseline.md`). Alpha held 4.75 million curated rows
(`docs/evidence/2026-10-24-architecture-assessment.md`).

No reader needed the raw rows: a reprocess reads the retained file again. Each read of a
series joined two layers to get the value condition and the unit evidence. Each reader
asks for whole channels, and no product read selects readings by their value.

## Decision

- The retained file holds the raw layer. The database holds no copy of it.
- fermPlot stores the normalized layer as one row for each channel of a generation. A very
  long channel uses several rows.
- The row holds the readings as arrays of equal length: elapsed time, value in the
  canonical unit, and row in the file. The arrays hold numbers only.
- The row also holds the value condition and the automatic quality of each reading. It
  holds the metric, the unit and the unit evidence of the channel one time. A reader needs
  no other row to interpret a value.
- fermPlot stores each curation as an override for one cell of the source file. It applies
  the overrides each time it reads the channel, so the database holds no curated copy.
- A reader fetches the rows of the channels that it needs and reduces the readings in the
  application.
- Assay results stay one row each.

Rule: `docs/contracts/measurement-rw.md`, "Channel rows".

## Rejected options

- **One row for each reading in each of three tables.** This was the earlier decision. It
  used about 230 times the bytes of the file, and each read joined two layers.
- **Keep the three tables, with fewer indexes or with TimescaleDB compression.** Each
  reading still has three rows. fermPlot reads by run
  and channel, not by a time range across runs.
- **Store the readings in Parquet files.** The readings would be outside transactions,
  backups and the workspace foreign keys.
- **Reduce the readings in SQL.** PostgreSQL must first expand each array into rows again,
  which costs the time that the arrays save.

## What would show it wrong

- A product read must select or sort readings by their value in SQL.
- In real instrument files, many readings are not `good`, not `finite` or not numbers.
  Then the shape of the arrays is wrong.
- A read of a short time window in a long channel is slow. Then a long channel needs
  shorter rows.
- A reader on the channel rows gives an output that differs from its golden export.

## Cost to reverse

Medium. The retained files hold the raw layer, so a reprocess of each source can write any
other storage form. Each reader and the code that applies curations must change.
