# Phase 3 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Metric Qualifiers and Versioning

- [ ] Add method/basis/wavelength fields to Metric.
- [ ] Add MetricRevision or version history table.
- [ ] Update schemas and API responses.

## 2) Mapping Persistence

- [ ] Add DataSource -> Metric mapping table.
- [ ] Persist resolver decisions per source.
- [ ] Expose mapping history in API.

## 3) Unit Normalization

- [ ] Define conversion rules or lookup table.
- [ ] Apply conversion in normalization stage.
- [ ] Store normalized unit on MeasurementNormalized.

## 4) Approval Workflow

- [ ] Flag auto-created metrics as unreviewed.
- [ ] Require admin approval to activate.
- [ ] Update API behavior to reflect status.

## 5) Tests and Docs

- [ ] Add tests for qualifier handling.
- [ ] Add tests for conversions.
- [ ] Update architecture docs.

## Exit Check

- [ ] Metrics have qualifiers and versions.
- [ ] Conversion rules applied in pipeline.
- [ ] Unreviewed metrics are clearly flagged.
