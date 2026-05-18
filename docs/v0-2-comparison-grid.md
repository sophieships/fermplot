# v0.2 Comparison Grid Verification

The small-multiples comparison grid is temporarily available through:

```text
/analytics/compare?runs=<run_ids>&view=grid
```

The grid reuses the sparse `POST /api/runs/compare` response, renders one
run/metric panel per available metric, synchronizes y-axis extents per metric,
and virtualizes rows for the 25-run synthetic comparison campaign. The final
visible overlay/grid toggle is intentionally left to #179.

Suggested local check:

```bash
cd frontend
bun run test:run src/features/comparison/__tests__/comparison-view.test.tsx src/features/comparison/__tests__/use-comparison-params.test.ts
bun run typecheck
```

Then run the frontend and open a comparison URL with `view=grid` at desktop and
mobile widths. Confirm that panels remain legible, rows virtualize without
layout jumps, and the existing overlay view still works without the `view`
parameter.
