# Phase 5 Issues (Linear-Ready)

## P5-01: Bulk Data Endpoint

Summary:
- Provide multi-run data in one request.

Scope:
- Implement `POST /runs/data/bulk` with metrics filter.
- Include alignment options and max_points.

Acceptance:
- API returns aligned data for multiple runs.

Dependencies:
- Phase 1 run model.

## P5-02: Alignment Anchor Support

Summary:
- Align runs by run start or event anchors.

Scope:
- Implement event anchor alignment using RunEvent.
- Return alignment metadata in response.

Acceptance:
- Alignment mode affects data as expected.

Dependencies:
- P5-01, RunEvent model.

## P5-03: Derived Metrics Storage

Summary:
- Persist analysis outputs with versioned params.

Scope:
- Add DerivedMetrics table.
- Store growth/yield/peaks per run.

Acceptance:
- Derived metrics can be queried without recompute.

Dependencies:
- P5-01.

## P5-04: Optional Cached Series

Summary:
- Improve performance for repeated comparisons.

Scope:
- Add CachedSeries storage or caching strategy.
- Define refresh policy.

Acceptance:
- Cache reduces compute time for repeated queries.

Dependencies:
- P5-01.

## P5-05: Frontend Data Contracts

Summary:
- Define response shapes for grid and overlay views.

Scope:
- Specify data shapes in API schemas.
- Update frontend validation schemas.

Acceptance:
- UI can render grid/overlay without ad-hoc transforms.

Dependencies:
- P5-01, P5-02.

## P5-06: Tests and Docs

Summary:
- Validate performance and alignment correctness.

Scope:
- Integration tests for alignment.
- Load tests for 20+ runs.

Acceptance:
- Tests pass and docs updated.

Dependencies:
- P5-02, P5-03.
