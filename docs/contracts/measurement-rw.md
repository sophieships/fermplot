# Measurement Read/Write Contract

**Status:** Locked on 2026-03-22  
**Backlog references:** `#197`, `#171`, `#172`, `#173`, `#174`, `#175`, `#184`, `#188`

## Summary

The repo already has a staged flow of raw → normalized → curated measurements. This contract defines which layer is authoritative for each use case, how quality state is stored, and where data corrections execute.

## Decisions

### Canonical read surfaces

- **Run detail:** read curated `Measurement`
- **Comparison and bulk data:** read curated `Measurement`
- **Export:** read curated `Measurement` for user-facing values; include normalized and source metadata only where explicitly needed
- **Quality review and rules debugging:** read `MeasurementNormalized`

This keeps curated data as the public source of truth while still using normalized data for validation and diagnostics.

### Canonical mutation surface

- All actual user-facing data corrections execute through one correction service operating on the curated layer.
- `CurationAction` records intent, history, and audit context around the executed correction.
- There must not be a second mutation path for change control or curation-specific edits.

### Action semantics

- `mark_invalid`
  - updates the curated correction surface
  - records lineage and a `CurationAction`
- `remap_metric`
  - updates `MetricMapping`
  - reprocesses affected curated rows through the same correction/reprocessing path
  - records a `CurationAction`
- `add_deviation_note`
  - is ledger-only
  - does not mutate measurement values

### Reversal semantics

- Reversal happens at the correction-service layer, not just by toggling a curation row.
- A reversal must restore the prior curated state and record corresponding lineage plus audit entries.

### Quality vocabulary

- The only quality enum values are `good`, `suspect`, and `bad`.
- Interpolation is represented as a validation flag, not a quality enum.
- The ingestion pipeline and database constraints must be updated to remove `questionable`.

### Shared flag shape

- Persist `validation_flags` as structured objects with this shape:
  - `{rule, severity, message, params}`
- `severity` is one of `info`, `warn`, or `error`.
- Rules may append multiple flags to a measurement.

### Flag propagation

- `MeasurementNormalized` is the authoritative storage location for rule output.
- Curated read surfaces must expose relevant quality state without inventing a second flag model.
- The default v1 behavior is:
  - keep normalized flags on `MeasurementNormalized`
  - propagate summary quality to curated rows as part of the normalize-to-curate step
  - expose detailed validation flags through quality-focused APIs or joined read services when needed

### Comparison and bulk-data behavior

- Comparison endpoints should read curated data, not normalized rows directly.
- Any normalized-data joins used internally for diagnostics must stay behind a service boundary and not redefine the public comparison contract.

## Required downstream behavior

### `#171`

- Extend the validation pipeline beyond min/max checks.
- Output structured `validation_flags` with the shared shape in this contract.

### `#172`

- Standardize existing `quality` and `validation_flags` fields instead of adding `quality_status` and `quality_reasons`.
- Expose quality state in retrieval APIs consistently with the curated-read contract.

### `#173`

- Model `CurationAction` as the ledger around the correction service.
- Store enough context to audit and reverse executable actions.

### `#174`

- Implement curation endpoints only.
- Do not define `GET /api/audit-logs`; that belongs to `#139`.

### `#175`

- Build bulk comparison reads on curated data.
- If normalized data is needed for diagnostics, keep that behind an internal service boundary.

### `#188`

- Change control should wrap curated corrections and metric edits in approval workflow.
- It must reuse the correction service and the metric revision mechanism instead of creating parallel systems.

## Non-goals

- No second public read model for comparison based on normalized rows
- No duplicate quality storage system
- No standalone measurement-edit endpoint that bypasses the correction service

## Value-fidelity oracle amendment (2026-09-02)

[`fixtures/value-fidelity/`](fixtures/value-fidelity/) is the canonical
value-fidelity oracle for the raw, normalized, and curated measurement layers and
their public run-data and comparison reads. Regeneration must run the committed
script through the real upload and ingestion pipeline against an explicitly
selected test database. A change to `expected.json` is permitted only when the
commit message cites the dated contract amendment that requires the new values.
