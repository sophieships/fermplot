# ADR-0005: A changed observation replaces its generation

Date: 2026-10-24. Status: decided; this is what alpha did on the date for ten of eleven
kinds of record, restated as the rule.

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

Current state lives in tables. Every command appends an audit row (hash-chained, ADR-0009)
and, on the workspace runner, a receipt. Observations change only by replacing a whole
generation: a new ingestion job writes new raw, normalized and curated rows, and the read
side selects the generation that is not superseded. Nothing updates a measurement value in
place. Curation changes `quality` and metadata through its own command and ledger, never
the value.

Two defaults travel with the rule:

- Evidence that changes without a new generation goes to a table keyed by (ingestion job,
  acquisition, metric), not into row JSON.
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
  `measurements_normalized` growing after the evidence table exists. Either means a writer
  is editing a generation in place.
- A product requirement for replayable curation history. Then the curation ledger becomes
  an event log for the curated layer only; raw and normalized stay generation-replaced.

## Reversibility

High for the rule, since it is the current behaviour. The evidence table is additive. A
later `superseded_by_id` on generations needs no second backfill because the curated
condition column already carries its own meaning.
