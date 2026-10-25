# ADR-0006: The run lifecycle is four statuses enforced in the database

Date: 2026-10-24. Status: decided; `chk_runs_status` and the archive command were
delivered in PR #1485.

## Context

`runs.status` was the one status column without a CHECK constraint (invariant R1 in
`docs/evidence/2026-10-24-architecture-assessment.md`, enforced by nothing). PR #1442 gave
the vocabulary a home, `core/run_status.py`: `draft`, `running`, `completed`, `archived`.
Alpha had 0 rows outside it, but the database accepted any string.

On alpha `completed` meant "a curated generation exists", not "the fermentation finished":
540 of 541 runs were written `completed` by the corpus loader with no lifecycle audit row,
and the upload path writes `draft` and then `completed` when the first generation commits.
Archive was a status change through a service that committed on its own
(`services/run_archive.py`), the third write shape ADR-0002 forbids.

## Decision

- `runs.status` is one of `draft`, `running`, `completed`, `archived`, enforced by
  `chk_runs_status`. The vocabulary lives in `core/run_status.py` and nowhere else.
- Archiving is a status change, not a delete and not a curation action. The reasons:
  `measurements.run_id` is `ON DELETE RESTRICT`; a hard delete would release the corpus run
  key and lose the identity its unique constraint exists to hold; and the curation ledger's
  vocabulary is about measurements, not runs. Restoring is a `PATCH` to any non-archived
  status. An archived run stays in its study and keeps its places in the study design;
  only a new place is refused.
- The five run writers (update, archive, event create, phase create and phase update) are
  commands
  on the workspace runner (`services/run_commands.py`). Each bumps `data_revision` when it
  changes what a chart shows. Each stages an audit row with the status before and after
  when the status moves.
- The corpus loader's `completed` runs carry the same audit row as an uploaded run's
  transition (ADR-0007), so the loader's lifecycle stops being the one nobody can see.

## Rejected alternatives

- **An archive interval** (archived-from and archived-to) instead of a status. Nothing
  reads "when was this archived" other than the audit ledger, which records it.
- **Ingestion writing `running`, or removing `running`.** Nothing wrote `running` on the
  date, and the run list filter the MCP server offers includes it. The decision keeps the
  value for a future live-acquisition writer and records that no current writer produces
  it.

## What would show it wrong

- A failed insert from a writer that sends a fifth value, once the CHECK exists.
- An audit query for run status transitions on alpha a month after the loader writes them.
  If it is still 0, the loader is not going through the writers.

## Reversibility

High. The CHECK is one revision; the archive command is one handler.
