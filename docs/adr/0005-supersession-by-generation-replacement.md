# ADR-0005: A changed observation replaces its generation

Date: 2026-10-24. Status: decided; this is what alpha does today for ten of eleven
aggregates, restated as the rule.

## Context

Three candidates were weighed for how a changed scientific fact is represented: bitemporal
rows, an event-sourced write model, and current-state tables with an audit ledger. Alpha's
evidence: observations change only by reprocessing, which writes a new `ingestion_job_id`
generation and retires the old one; authored evidence (`experiment_changes`, scalar pins,
retained manifests, receipts) is immutable by trigger; nothing is deleted except sessions
and control rows; 0 curation actions in five weeks. The one deviation is the in-place
rewrite of `measurements_normalized.norm_metadata` (1.59 M updates) and curated
`measurement_metadata` (8,105) by the unit-evidence restamp.

## Decision

Current state lives in tables. Every command appends an audit row (hash chained) and, on
the workspace spine, a receipt. Observations change only by replacing a whole generation:
a new ingestion job writes new raw, normalized and curated rows, and the read side selects
the non-superseded generation (merged DM-3). Nothing updates a measurement value in place;
curation changes `quality` and metadata through its own command and ledger, never the value.

Two defaults travel with the rule:

- Evidence that changes without a new generation goes to a per-generation or
  per-acquisition table, keyed by (ingestion job, acquisition, metric), not into row JSON.
- Every state column gets a CHECK and every status change an audit row with
  `before.status` and `after.status`, so lifecycles are observable. On alpha 0 run status
  transitions were observable in 3,580 audit rows.

Soft-delete columns are not adopted: the reset procedure deletes by workspace in dependency
order, and a `deleted_at` column would be a third lifecycle vocabulary with no reader.

## Rejected alternatives

- **Bitemporal rows.** Valid-time columns would be empty on 99.8 % of rows; the only
  "as of" question the product asks is answered by the ledger for metadata and by the
  generation id for data.
- **Event-sourced write model.** Receipts and `experiment_changes` are nearly this for
  studies; runs would need the same, and the bulk generation inserts (4.75 M rows per
  corpus load) do not replay sensibly. The 184 triggers enforce invariants on state.

## What would show it wrong

- Probe M7 (one canonical generation per source) rising above 0, or `n_tup_upd` on
  `measurements_normalized` growing after the evidence table exists. Either means a writer
  is editing a generation in place.
- A product requirement for replayable curation history. Then the curation ledger becomes
  an event log for the curated layer only; raw and normalized stay generation-replaced.

## Reversibility

High for the rule (it is the current behaviour). The evidence table is additive. A later
`superseded_by_id` on generations needs no second backfill because the curated condition
column already carries its own meaning.
