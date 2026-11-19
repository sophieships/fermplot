# ADR-0005: A changed observation replaces its generation

Date: 2026-10-24, revised 2026-11-09 (#1981). Status: decided; this is what alpha did on
the date for ten of eleven kinds of record, restated as the rule. The decision in #1990
keeps the rule and changes what a generation's rows are.

## Context

Three ways to represent a changed scientific fact were weighed. **Bitemporal rows** keep a
valid-from and valid-to time on every row. An **event-sourced write model** stores every
change as an event and rebuilds state from the events. **Current-state tables with an audit
ledger** keep the latest state in ordinary rows and record each change beside them.

Alpha's evidence on the date: observations changed only by reprocessing, which writes a new
generation under a new `ingestion_job_id` and retires the old one. Authored evidence
(study changes, scalar pins, retained manifests, receipts) was immutable by trigger.
Nothing was deleted except sessions and control rows. There were 0 curation actions in five
weeks. The one deviation was the in-place rewrite of `measurements_normalized.norm_metadata`
(1.59 million updates) and curated `measurement_metadata` (8,105) by the job that rewrote
unit evidence in place.

## Decision

Current state lives in tables. Every command appends an audit row (append-only, ADR-0009)
and, on the workspace runner, a receipt.

A reprocess replaces a whole generation. A new ingestion job writes new raw, normalized
and curated rows, and the same points once more as channel rows (`measurement_channels`),
which no reader uses yet (#1990); in the same transaction `_replace_canonical_generation`
(`services/ingestion_pipeline.py`) deletes the source's rows written by every other job
and moves those jobs to `superseded`. A source therefore holds one generation of rows, and
readers need no filter to find it. A time-series reprocess then replays the source's
applied curation actions onto the new rows (`services/curation_replay.py`).

Three writers change a generation's rows in place, and only these:

- Curation, through its own command and recorded action, which keeps the state before for
  reversal. It changes `quality` and metadata, and `edit_value`
  (`services/correction_service.py`) replaces the curated value itself. Curation never
  changes a raw, normalized or channel row.
- A new run origin restates `time_hours` on the channel rows, and marks the channel rows
  of a relative source as projected (`services/run_temporal_boundaries.py`). It changes no
  raw, normalized or curated row.
- Unit-evidence restamping rewrites `norm_metadata` on normalized rows
  (`restamp_superseded_evidence`, `services/scientific_readiness.py`) and copies the
  evidence onto a channel row once every point of the channel carries it.

Two defaults travel with the rule:

- Evidence that changes without a new generation is held once per channel, not copied
  into every row's JSON. Unit evidence does not follow this yet (ADR-0004).
- Every state column gets a CHECK, and every status change writes an audit row with the
  status before and after, so lifecycles are observable. On alpha 0 run status transitions
  were observable in 3,580 audit rows.

Soft-delete columns are not adopted. The reset procedure deletes by workspace in dependency
order, and a `deleted_at` column would be a third lifecycle vocabulary with no reader.

## Rejected alternatives

- **Bitemporal rows.** Valid-time columns would be empty on 99.8 % of rows. The only "as of"
  question the product asks is answered by the ledger for metadata and by the generation id
  for data.
- **Event-sourced write model.** Receipts and study changes are nearly this for studies.
  Runs would need the same, and the bulk generation inserts (4.75 million rows per corpus
  load) do not replay sensibly. The 184 triggers enforce invariants on state, not on events.

## What would show it wrong

- Invariant M7 (one canonical generation per source) rising above 0, or the update count on
  `measurements_normalized` growing after unit evidence is held per channel. Either means a
  writer outside the three above is editing a generation in place.
- A product requirement for replayable curation history. Then the curation ledger becomes
  an event log for the curated layer only; raw and normalized stay generation-replaced.

## Reversibility

High for the rule, since it is the current behaviour. The evidence table is additive. A
later `superseded_by_id` on generations needs no second backfill because the curated
condition column already carries its own meaning.
