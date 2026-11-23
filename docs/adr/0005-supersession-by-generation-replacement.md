# ADR-0005: A reprocess replaces the generation of a source, and a curation is kept apart from it

## Problem

fermPlot had to decide how to store a changed scientific fact. The options were rows with
a valid time, a log of events, and tables of the current state with an audit trail.

On alpha, observations changed only when a reprocess wrote a new generation. There were 0
curations in five weeks. One writer broke the pattern: it rewrote the unit evidence of
1.59 million normalized rows in place
(`docs/evidence/2026-10-24-architecture-assessment.md`).

## Decision

- Ordinary tables hold only the current state. Each command that changes data adds
  entries to the audit trail (ADR-0009). A workspace command also stores a receipt.
- A successful reprocess makes a new generation. In the same transaction, fermPlot deletes
  the older generations of the source and gives their ingestion jobs the status
  `superseded`.
- A failed reprocess leaves the current generation. Thus a source has one generation, and a
  reader needs no filter to find it.
- A curation does not change the generation. fermPlot stores it as an override for one
  cell of the source file, and applies it when it reads the channel (ADR-0004).
- An override names no generation, so a reprocess keeps it. A reprocess applies each
  curation again and records the outcome for each one.
- After a generation commits, only three writers change its rows: a change of the time
  origin, new unit evidence, and a unit review.
- Tables have no soft-delete column. fermPlot deletes a row that is out of use, or the status
  of the row says so.

Rule: `docs/contracts/ingestion-worker.md`, "Replay and visibility", and
`docs/contracts/workspace-writer-inventory.md`, "Measurement writers".

## Rejected options

- **Rows with a valid-from and a valid-to time.** The only "as of" questions that fermPlot
  asks have other answers: the audit trail for metadata, and the generation for data.
- **A log of events from which fermPlot rebuilds the state.** One corpus load inserts
  millions of readings, which do not replay well as events. The database triggers check
  the state, not the events.
- **Keep the older generations and mark the current one.** Each reader would then need a
  filter for the current generation.
- **Write a curation into the stored readings.** This was the earlier decision. A reprocess
  replaced the readings, and fermPlot had to find each curation again in the new rows.
  The stored reading also no longer showed what ingestion made.

## What would show it wrong

- After a reprocess commits, a source holds readings from two ingestion jobs.
- A writer outside the three above updates a stored channel of a committed generation.
- A user needs to see the data of an earlier data revision. Then fermPlot must keep older
  generations.

## Cost to reverse

Medium. To keep older generations is a small change to the writer. Each reader then needs
a filter for the current generation.
