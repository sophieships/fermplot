# ADR-0006: A run status describes the record, and archiving is a status

## Problem

The database accepted any text as the status of a run. No document said what `completed`
meant. fermPlot gave it to a run when ingestion made its first generation, but the name
suggests that the fermentation ended. The code that archived a run committed outside the
command runner. The corpus loader wrote `completed` directly, so its runs had no audit
entry for the change. (`docs/evidence/2026-10-24-architecture-assessment.md`, invariant
R1.)

## Decision

- A run has one of four statuses: `draft`, `running`, `completed` and `archived`. The
  database refuses any other value and any move that the contract does not list.
- The status describes the record of the run in fermPlot. It does not describe the
  fermentation. `completed` tells you that the run holds at least one observation.
- To archive a run is to change its status. fermPlot does not delete the run. The run
  keeps its data, its study and its planned unit, and a person can restore it.
- A person can restore an archived run to `draft`, or to `completed` if the run holds an
  observation. A person cannot move a run between `draft` and `completed`: only ingestion
  does.
- fermPlot keeps `running` for data that arrives during the fermentation. No part of
  fermPlot sets it.
- Each change to a run is a command on the workspace runner (ADR-0002). Each change of
  status adds an entry to the audit trail.
- The corpus loader changes the status in the same way as an upload (ADR-0007).

Rule: `docs/contracts/state-machine-inventory.md`, "Run status".

## Rejected options

- **Delete the run.** A deleted run frees its key, and a later load can then make a
  second run with that key. The delete also removes the data.
- **Record the archive as a curation.** A curation is an action on readings, and an
  archive is an action on a run.
- **Store an archive interval, with a start and an end, in place of a status.** Only the
  audit trail needs the time of the archive, and it records it.
- **Let a person restore a run to any status.** A run with no data could then become
  `completed`.
- **Let ingestion set `running`, or remove `running`.** No writer set it, and the run
  list of the MCP server offers it as a filter. It stays for a later writer.

## What would show it wrong

- A writer sends a fifth status and the database accepts it.
- A run that the corpus loader made has no audit entry for its change to `completed`.
- Users read `completed` as "the fermentation ended". Then the status needs a second
  field for the state of the fermentation, or new names.

## Cost to reverse

Low. The check on the status is one database revision, and the archive is one command.
