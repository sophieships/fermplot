# Phase 6 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Offline Assay Support

- [ ] Define assay schema and required metadata.
- [ ] Implement assay ingestion endpoints.
- [ ] Support CSV and manual entry.

## 2) Instrument Context

- [ ] Add probe/instrument metadata model.
- [ ] Store calibration records and coefficients.
- [ ] Record sensor swaps as RunEvents.

## 3) Equipment Linkage

- [ ] Link equipment usage to Run.
- [ ] Store usage logs with timestamps.

## 4) Run Export

- [ ] Implement export endpoint for full run packet.
- [ ] Include raw, normalized, curated, and events.

## 5) Tests and Docs

- [ ] Add tests for assay ingestion.
- [ ] Add tests for export package.
- [ ] Update architecture docs.

## Exit Check

- [ ] Offline assays appear in run analytics.
- [ ] Calibration data is queryable.
- [ ] Export bundle is complete.
