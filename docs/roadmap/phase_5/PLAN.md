# Phase 5 Plan: Multi-Run Analytics and Alignment

Purpose: enable 20+ run comparisons with alignment anchors and reusable derived
metrics.

## Objectives

1) Add bulk data endpoints for multi-run queries.
2) Support alignment modes (absolute, run start, event anchor).
3) Persist derived metrics and cache interpolated series.
4) Provide comparison-ready outputs for frontend.

## Inputs (Current State)

- Single-run analytics and visualization exist.
- No bulk multi-run endpoints.

## Deliverables

1) APIs:
   - `POST /runs/data/bulk`
   - Alignment options: absolute, run_start, event_anchor
   - Interpolation options and max points

2) Data storage:
   - DerivedMetrics table with versioned parameters
   - Optional CachedSeries table (if required for performance)

3) Frontend support:
   - Data structures for grid and overlay views

## Performance Targets (Initial)

- Max runs per request: 25 soft, 50 hard.
- Max points per run: 5,000.
- Response size: <= 50 MB; return `truncated=true` when capped.
- Target latency: <= 2s for 20 runs x 1,000 points (dev); <= 5s worst-case.

## Critical Changes

- Use event anchors for alignment when provided.
- Derived metrics must be versioned and reproducible.

## Checks and Exit Criteria

- Bulk queries support 20+ runs with stable performance.
- Alignment modes produce consistent results.
- Derived metrics are stored and reused.

## Outputs and Locations

- APIs: `backend/app/api/endpoints`
- Models: `backend/app/models`
- Docs: `docs/roadmap/phase_5`
