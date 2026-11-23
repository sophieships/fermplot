# ADR-0005: A reprocess replaces the generation of a source, and fermPlot stores each curation apart from the readings

## Problem

The data of a run can change: a reprocess reads a file again, and a scientist curates a
reading. fermPlot had to decide what to keep after a change. The options were:

- keep every earlier value, each with the time from which and the time until which it
  was true;
- keep a list of events, and build the current data from the list;
- keep only the current data, with an audit trail of the changes.

On alpha, the test deployment of the team, observations changed only when a reprocess
wrote a new generation. There were 0 curations in five weeks. One operator command
replaced the unit evidence of 1.59 million rows of an existing generation. No rule said
which programs can change a stored generation
(`docs/evidence/2026-10-24-architecture-assessment.md`).

## Decision

- The tables hold only the current data. Each command that changes data adds entries to
  the audit trail (ADR-0009). A workspace command also stores a receipt.
- A successful reprocess makes a new generation. In the same transaction, fermPlot
  deletes the older generations of the source and gives their ingestion jobs the status
  `superseded`.
- A failed reprocess leaves the current generation. Thus a source has one generation,
  and a reader needs no filter to find it.
- A curation does not change the generation. fermPlot stores a quality mark or a
  changed number as an override for one reading. It applies the override when it reads
  the channel (ADR-0004).
- An override names no generation, so a reprocess keeps it. After a reprocess, fermPlot
  applies each curation again and records the outcome for each one.
- Three programs can change a stored generation, and no other program does:
  1. a change of the time origin calculates the elapsed times again;
  2. an operator command replaces the unit evidence;
  3. a command records the review of the unit of a channel.
- fermPlot has no "deleted" mark on a row. It deletes a row that is out of use, or the
  status of the row shows it, as `archived` does for a run.

Rule: `docs/contracts/ingestion-worker.md`, "Replay and visibility", and
`docs/contracts/workspace-writer-inventory.md`, "Measurement writers".

## Rejected options

- **Keep every earlier value with the times between which it was true.** fermPlot asks
  two questions about the past, and both have other answers. The audit trail shows who
  changed a record and when. The generation shows which ingestion made the current
  readings.
- **A list of events from which fermPlot builds the current data.** One bulk load
  inserts millions of readings. To build the current data from that many events is
  slow. The database checks only the current data, so it could not check the events.
- **Keep the older generations and mark the current one.** Each reader would then need a
  filter for the current generation.
- **Write a curation into the stored readings.** This was the earlier decision. A
  reprocess replaced the readings, and fermPlot had to find each curation again in the
  new rows. The stored reading also no longer showed what ingestion made.

## What would show it wrong

- After a reprocess commits, a source holds readings from two ingestion jobs.
- A program outside the three above changes a stored channel of a committed generation.
- A user needs to see the data of an earlier data revision. Then fermPlot must keep
  older generations.

## Cost to reverse

Medium. To keep older generations is a small change to ingestion. Each reader then
needs a filter for the current generation.
