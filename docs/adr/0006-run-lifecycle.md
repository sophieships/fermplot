# ADR-0006: The run lifecycle is four statuses enforced in the database

Date: 2026-10-24. Status: decided; `chk_runs_status` and the archive command are delivered
on `assess/31-run-slice`.

## Context

`runs.status` was the one status column without a CHECK (probe R1, `none`). PR #1442 gave
the vocabulary a home (`core/run_status.py`: `draft`, `running`, `completed`, `archived`),
and alpha had 0 rows outside it, but the database accepted any string. As observed on
alpha, `completed` means "a curated generation exists", not "the fermentation finished":
540 of 541 runs were written `completed` by the corpus loader with no lifecycle audit row,
and the upload path writes `draft` then `completed` when the first generation commits.
Archive was implemented as a status change through a service that committed
(`services/run_archive.py`), the third write shape ADR-0002 forbids.

## Decision

- `runs.status` is one of `draft`, `running`, `completed`, `archived`, enforced by
  `chk_runs_status`. The vocabulary lives in `core/run_status.py` and nowhere else.
- Archiving is a status change, not a delete and not a curation action: `measurements.run_id`
  is `ON DELETE RESTRICT`, a hard delete would release the corpus run key and lose the
  identity the unique constraint exists to hold, and the curation ledger's action vocabulary
  is measurement-level. Restoring is `PATCH` with any non-archived status. An archived run
  keeps its experiment home and bindings; only new bindings are refused.
- The five run writers (rename, archive, event create, phase create and update) are commands
  on the workspace spine (`services/run_commands.py`), each bumping `data_revision` when it
  changes what a chart shows, each staging an audit row with `before.status` and
  `after.status` when the status moves.
- The corpus loader's `completed` runs carry the same audit row as an uploaded run's
  transition (ADR-0007), so the only observed lifecycle stops being the loader's.

## Rejected alternatives

- **An archive interval** (archived-from / archived-to) rather than a status. Nothing reads
  "when was this archived" other than the audit ledger, which records it.
- **A `running` status written by ingestion.** Nothing writes `running` today and the MCP
  filter offers it; the decision keeps the value for a future live-acquisition writer and
  records that no current writer produces it, rather than removing it from the vocabulary
  and the filter.

## What would show it wrong

- Probe R1 after the CHECK: a failed insert in a writer that sends a fifth value.
- An audit query for run status transitions on alpha a month after the loader writes them:
  if it is still 0, the loader is not going through the writers.

## Reversibility

High. The CHECK is one revision; the archive command is one handler.
