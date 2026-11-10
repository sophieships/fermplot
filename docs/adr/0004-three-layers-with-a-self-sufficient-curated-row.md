# ADR-0004: Three measurement layers, and the curated row is self-sufficient

Date: 2026-10-24, revised 2026-11-09 (#1981). Status: superseded by the decision in #1990
(measurement storage as channel arrays), whose ADR is written when that work replaces the
three layers. The curated `value_condition` column and its two CHECK constraints were
delivered in PR #1485 (revision `run_slice_20261023_01`). The move of unit evidence onto
the curated row was not delivered.

## Context

An observation is stored three times. `measurements_raw` holds what arrived.
`measurements_normalized` holds how it was interpreted: the resolved unit, validation
flags and the **value condition**, which says whether a number is present and if not why.
`measurements` holds the **curated** row, the one the scientist reads. Alpha held 4.75
million rows in each layer, with triggers that keep job, source, acquisition and workspace
equal across layers; the lineage invariants M1 to M3, M16, W5 and W6 in
`docs/evidence/2026-10-24-architecture-assessment.md` had 0 violations.

Reads did not respect the layering. Every series read joined `measurements` to
`measurements_normalized` for two facts, the value condition and the unit evidence
(`services/retained_measurements.py`, `measurement_series_statement`). "No number here"
was represented three ways: an enum on raw and normalized rows, a NaN sentinel on curated
rows, and a join each reader performed to translate one into the other. Manual and corpus
rows had no condition at all. The 2026-10-15 CHECK on the source tables encoded "carries a
number" as `IS NOT NULL`, so the row `('finite', NaN)` passed it.

## Decision

Keep three layers. The curated row carries everything a reader needs to interpret its own
value.

- Raw and normalized rows are written by the generation that owns them and are not
  immutable. Two writers update them in place: a new run origin restates `time_hours` and
  fills a projected `ts_utc` on all three layers (`rebase_timestamp_measurements` and
  `project_relative_frame_timestamps` in `services/run_temporal_boundaries.py`), and
  unit-evidence restamping rewrites `norm_metadata` on normalized rows
  (`restamp_superseded_evidence` in `services/scientific_readiness.py`).

- `measurements.value_condition` is copied from the normalized row when the curated row
  is written, under the corrected CHECK
  `(value_condition = 'finite') = (value_numeric IS NOT NULL AND value_numeric <> 'NaN')`.
  NaN stays in the column and on the wire, as the run-data contract names it. Readers test
  the condition, not the sentinel.
- Series reads still join the normalized layer, for unit evidence only. Unit evidence
  stays in `norm_metadata`; no table keyed by (ingestion job, acquisition, metric) exists.
- A backfill that cannot read lineage infers at most one thing: a finite number is
  `finite` and NaN is `nan`. The revision says so in its docstring.

## Rejected alternatives

- **Two layers, dropping normalized.** The job that rewrote unit evidence in place changed
  normalized metadata because unit evidence is a normalization fact. With two layers it would have rewritten the
  rows the scientist sees, and a curator could then "fix" a unit resolution. The contract
  separates those two decisions on purpose.
- **Event-sourced observations.** Replay cost grows with history, 4.75 million events per
  corpus load. Alpha had 0 curation actions, so a replayable curation history is not a
  requirement.
- **Keep the curated NaN as the only marker and the join as the translator.** The join
  yields one boolean, not the condition, and only for rows with a normalized parent. The
  sentinel and the enum can disagree, which is the case the CHECK had to patch.

## What would show it wrong

- A reader that still needs the normalized join after unit evidence moves. Then the curated
  layer was never self-sufficient and the model should collapse to two layers.
- A real export that produces a condition the six values cannot name. Then the enum is the
  problem, not the layer.
- `alembic upgrade` on a copy of alpha: equal row counts in every table before and after,
  and the curated CHECKs valid. Measured in `docs/evidence/2026-10-24-alpha-copy-upgrade.md`.
- Golden outputs unchanged by the column. `test_golden_exports`, the scientific-method
  goldens, the publication HTML golden and `series-data.json` all passed on the slice; only
  the OpenAPI snapshot changed, for the receipt responses.
- The test cost. Fixtures that seed non-finite curated rows must now state the condition;
  ten backend test files changed for that and two new ones were added. Migration tests that seed a historical schema
  through the current ORM needed Core inserts and a deferred column. Every new curated
  column pays that second cost again, which argues for seeding historical schemas with
  SQL, not the ORM.

## Reversibility

Medium. Dropping the column and the CHECKs is one revision and loses nothing the normalized
row does not still hold. Moving unit evidence is the one-way step: once readers stop
joining, the normalized table can be partitioned or archived without touching a chart.
