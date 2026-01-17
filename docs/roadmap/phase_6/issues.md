# Phase 6 Issues (Linear-Ready)

## P6-01: Offline Assay Data Model

Summary:
- Add schema for offline assays with method metadata.

Scope:
- Define assay measurement types and required fields.
- Add model and migration.

Acceptance:
- Assay measurements can be stored with method qualifiers.

Dependencies:
- Phase 3 metric qualifiers.

## P6-02: Assay Ingestion Endpoints

Summary:
- Support CSV and manual assay entry.

Scope:
- Add upload endpoint and manual entry endpoint.
- Validate required assay metadata.

Acceptance:
- Assays can be ingested and linked to Run.

Dependencies:
- P6-01.

## P6-03: Instrument Calibration Metadata

Summary:
- Store probe IDs and calibration data.

Scope:
- Add calibration record model.
- Link calibration to Run and instrument.

Acceptance:
- Calibration metadata is queryable.

Dependencies:
- Phase 1 Run model.

## P6-04: Equipment Usage Linkage

Summary:
- Associate equipment usage with Runs.

Scope:
- Add equipment usage link table or extend existing plans.
- Store usage timestamps.

Acceptance:
- Runs reference equipment usage logs.

Dependencies:
- P6-03.

## P6-05: Run Export Package

Summary:
- Export a complete run packet.

Scope:
- Add export endpoint and format (zip or structured JSON).
- Include raw, normalized, curated, events, and audit logs.

Acceptance:
- Export is reproducible and complete.

Dependencies:
- Phase 2 pipeline.

## P6-06: Tests and Docs

Summary:
- Validate assay ingestion and export behavior.

Scope:
- Add integration tests.
- Update roadmap docs.

Acceptance:
- Tests pass and docs updated.

Dependencies:
- P6-02, P6-05.
