# Phase 2 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Data Model

- [ ] Add MeasurementRaw model.
- [ ] Add MeasurementNormalized model.
- [ ] Add IngestionJob model.
- [ ] Add MetricMapping model for resolution history.
- [ ] Add lineage references between stages.

## 2) Pipeline Orchestration

- [ ] Implement intake step (checksum, DataSource link).
- [ ] Implement parse step (populate MeasurementRaw).
- [ ] Implement normalize step (resolve metric + unit).
- [ ] Implement validate step (structural checks).
- [ ] Implement curate step (write Measurement).

## 3) Idempotency and Replay

- [ ] Ensure repeat ingestion does not duplicate data.
- [ ] Add reprocess endpoint for a DataSource.

## 4) API Support

- [ ] Add job status endpoint.
- [ ] Add ingestion history per Run.

## 5) Docs and Tests

- [ ] Add pipeline sequence diagram.
- [ ] Add tests for each stage.
- [ ] Update architecture roadmap.

## Exit Check

- [ ] Pipeline stages persisted in DB.
- [ ] Replay works without duplication.
- [ ] Job status visible via API.
