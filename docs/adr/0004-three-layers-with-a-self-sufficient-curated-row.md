# ADR-0004: Three measurement layers, and the curated row is self-sufficient

Date: 2026-10-24. Status: decided; the curated `value_condition` column and its CHECK are
delivered on `assess/31-run-slice` (revision `run_slice_20261023_01`); unit evidence still
lives on the normalized row.

## Context

Observations are stored three times: `measurements_raw` (what arrived),
`measurements_normalized` (how it was interpreted: unit resolution, validation flags, value
condition) and `measurements` (what the scientist reads). Alpha holds 4.75 M rows in each,
with triggers that keep job, source, acquisition and workspace equal across layers (probes
M1 to M3, M16, W5, W6: 0 violations).

Reads did not respect the layering. Every series read outer-joined `measurements` to
`measurements_normalized` for two facts, the value condition and unit evidence
(`services/retained_measurements.py`, `measurement_series_statement`), and the join is what
made the comparison shape touch a million buffers for twelve runs. "Unavailable" was
represented three ways: an enum on raw and normalized rows, a NaN sentinel on curated rows,
and a join each reader performed to translate one into the other. Manual and corpus rows
had no condition at all. The 2026-10-15 CHECK on the source tables encoded "carries a
number" as `IS NOT NULL`, so the row `('finite', NaN)` passed it.

## Decision

Keep three layers. Raw and normalized rows are immutable per generation. The curated row
carries everything a reader needs to interpret its own value:

- `measurements.value_condition`, copied from the normalized row at promotion, under the
  corrected CHECK `(value_condition = 'finite') = (value_numeric IS NOT NULL AND
  value_numeric <> 'NaN')`. NaN stays in the column and on the wire, as the run-data contract
  names it; readers test the condition, not the sentinel.
- The next column to move is the unit-evidence fingerprint, after which no series read
  joins the normalized layer. Until then the join remains for unit evidence only.
- Facts that change without a new generation (unit evidence, readiness) belong in a
  per-generation or per-acquisition evidence table, not in row JSON. The 1.59 M in-place
  updates of `norm_metadata` on alpha are the cost of the current placement.
- A backfill that cannot read lineage infers at most one thing: a finite number is `finite`,
  NaN is `nan`. The revision says so in its docstring.

## Rejected alternatives

- **Two layers** (drop normalized). The restamp rewrote normalized metadata because unit
  evidence is a normalization fact; with two layers it would have rewritten the rows the
  scientist sees, and a curator could "fix" a unit resolution. The contract separates the
  two decisions on purpose.
- **Event-sourced observations.** Replay cost grows with history (4.75 M events per corpus
  load); alpha has 0 curation actions, so replayable curation history is not a requirement.
- **Keep curated NaN as the only marker and the join as the translator** (the merged DM-2
  choice [C]). Measured against: the join yields one boolean, not the condition, and only
  for rows with a normalized parent; the sentinel and the enum can disagree, which is the
  case the CHECK had to patch.

## What would show it wrong

- A reader that still needs the normalized join after unit evidence moves. Then the curated
  layer was never self-sufficient and the model should collapse to two layers.
- A real export that produces a condition the six values cannot name. Then the enum is the
  problem, not the layer.
- `alembic upgrade` on a copy of alpha: equal row counts in every table before and after,
  and the two curated CHECKs valid. Measured on the runner host (see the assessment summary).
- Golden outputs unchanged by the column: `test_golden_exports`, the scientific-method
  goldens, the publication HTML golden, and `series-data.json` all pass on the slice; only
  the OpenAPI snapshot changed, for the receipt responses.
- The test cost: fixtures that seed non-finite curated rows must now state the condition.
  Ten backend test files changed for that on the slice; migration tests that seed with the
  current ORM at a historical revision needed Core inserts and a deferred column. Every new
  curated column pays the second cost again, which argues for seeding historical schemas
  with SQL, not the ORM.

## Reversibility

Medium. Dropping the column and the CHECKs is one revision and loses nothing the normalized
row does not still hold. Moving unit evidence is the one-way step: once readers stop joining,
the normalized table can be partitioned or archived without touching a chart.
