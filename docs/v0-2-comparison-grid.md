# v0.2 Comparison Views Verification

The comparison workspace exposes overlay and small-multiples views through the
view toggle in the page toolbar. The URL state is:

```text
/analytics/compare?runs=<run_ids>
/analytics/compare?runs=<run_ids>&view=grid
```

Overlay remains the default and renders all returned run/metric traces on a
single chart. Grid mode reuses the same sparse `POST /api/runs/compare`
response, renders one run/metric panel per available metric, synchronizes
y-axis extents per metric, and virtualizes rows for the selected cohort. The
run selector can discover every run in larger synthetic campaigns through
server-side search and pagination, while the comparison contract intentionally
caps each selected cohort at 12 runs. Grid chart instances are connected so
inside zoom, pan, and crosshair hover interactions stay synchronized across
visible panels.

The context controls send the existing backend comparison contract fields when
populated: `event_anchor`, `phase_filter`, `requested_unit`, and strict
`compatibility_mode`.

Suggested local check:

```bash
cd frontend
bun run test:run src/features/comparison/__tests__/comparison-view.test.tsx src/features/comparison/__tests__/use-comparison-params.test.ts
bunx biome check src/features/comparison/comparison-view.tsx src/features/comparison/hooks/use-comparison-params.ts src/features/comparison/__tests__/comparison-view.test.tsx src/features/comparison/__tests__/use-comparison-params.test.ts
bun run typecheck
```

Then run the frontend and open a comparison URL at desktop and mobile widths.
Confirm that the toolbar toggle preserves selected runs and metrics, overlay
remains the default without `view=grid`, grid panels remain legible, rows
virtualize without layout jumps, and synchronized zoom/hover works across grid
panels.
