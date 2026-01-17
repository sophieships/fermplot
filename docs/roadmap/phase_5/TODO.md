# Phase 5 TODO

Status legend:
- [ ] not started
- [~] in progress
- [x] complete

## 1) Bulk Data APIs

- [ ] Design request/response for multi-run data.
- [ ] Implement `POST /runs/data/bulk`.
- [ ] Add alignment modes and interpolation options.

## 2) Derived Metrics Storage

- [ ] Add DerivedMetrics table with versioned params.
- [ ] Store growth/yield/peaks results per run.

## 3) Caching (Optional)

- [ ] Add CachedSeries table or caching strategy.
- [ ] Define eviction or refresh policy.

## 4) Frontend Alignment

- [ ] Define structures for grid and overlay charts.
- [ ] Ensure alignment metadata exposed to UI.

## 5) Tests and Docs

- [ ] Load tests for 20+ runs.
- [ ] Integration tests for alignment modes.
- [ ] Update architecture docs.

## Exit Check

- [ ] Bulk APIs return aligned data for 20+ runs.
- [ ] Derived metrics reused without recompute.
