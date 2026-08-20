# Run Data Contract

**Status:** Locked on 2026-05-08

This contract covers `GET /api/runs/{run_id}/data`, the backend `RunDataResponse`
schema, the frontend `RunDataResponseSchema`, and the run time-series chart.

## Contract Summary

- The response contains one run-level `unified_time` array: the sorted union of all
  returned measurement timestamps after quality filtering and optional downsampling.
- Each variable contains its own sparse `times` and `values` arrays. Those arrays must
  have the same length, and each `times[index]` pairs with `values[index]`.
- Variable `times` arrays are sorted in ascending order.
- A variable is not required to have a value at every `unified_time` entry. This is
  intentional because uploaded bioprocess CSVs can contain variables sampled at
  different frequencies.
- Every variable timestamp must be present in `unified_time`.
- Supported query parameters are `max_points` and `quality`. The endpoint does not
  currently support per-variable filtering or start/end time windows.

## Enforcement

Each bullet above is enforced in code, not by convention. The five sites:

| Surface | Where | What it enforces |
| --- | --- | --- |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | `times` and `values` are equal length, `times` is sorted ascending, `unified_time` is sorted and unique, and every variable timestamp is present in `unified_time`. |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`/runs/{run_id}/data`) | Serves the sparse per-variable series and applies quality filtering and `max_points` downsampling before the schema validates. |
| Frontend validation | `frontend/src/lib/validation/runs.schema.ts` | The same invariants re-checked on arrival, through `superRefine` on the variable and response schemas. |
| Frontend API params | `frontend/src/lib/api/endpoints/runs.ts` (`RunDataParams`) | Advertises `max_points` and `quality` only -- the two parameters the endpoint accepts. |
| Chart rendering | `frontend/src/components/charts/run-time-series-options.ts` | Pairs `variable.times[index]` with `variable.values[index]`, never with `unified_time[index]`. Consumed by `run-time-series-chart.tsx`. |

## Verification

Use these checks from the documented working directories:

```bash
cd backend && uv run pytest tests/test_runs_api.py
cd frontend && npm run test:run -- src/lib/validation/__tests__/runs.schema.test.ts
```

Broader PR validation should also run the repository's backend and frontend check
commands before merge.
