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

## Drift Matrix

| Surface | Before | After | Evidence |
| --- | --- | --- | --- |
| Backend schema | `RunDataVariable` described series fields but did not validate that `times` and `values` were paired. | `RunDataVariable` rejects mismatched `times` and `values` lengths, unsorted variable times, and variable times outside `unified_time`. | `backend/app/schemas/runs.py`; `backend/tests/test_runs_api.py` |
| Backend endpoint | `GET /api/runs/{run_id}/data` returned sparse per-variable series while `unified_time` represented all returned timestamps. | Endpoint behavior is retained and documented as the contract. | `backend/app/api/endpoints/runs.py`; `backend/tests/test_runs_api.py` |
| Frontend validation | Zod required every variable's `values.length` to equal `unified_time.length`, rejecting valid sparse backend payloads. | Zod requires each variable's `times.length` to equal `values.length`, each variable timestamp to exist in `unified_time`, and variable times to be sorted. | `frontend/src/lib/validation/runs.schema.ts`; `frontend/src/lib/validation/__tests__/runs.schema.test.ts` |
| Frontend API params | `RunDataParams` advertised unsupported `variables`, `start_time`, and `end_time` fields. | `RunDataParams` advertises only backend-supported `max_points` and `quality`. | `backend/app/api/endpoints/runs.py`; `frontend/src/lib/api/endpoints/runs.ts` |
| Chart rendering | The chart paired `unified_time[index]` with `variable.values[index]`, assuming dense aligned arrays. | The chart pairs `variable.times[index]` with `variable.values[index]`. | `frontend/src/components/charts/run-time-series-chart.tsx` |

## Before/After Contract Table

| Topic | Previous frontend assumption | Current source-backed contract |
| --- | --- | --- |
| Timeline density | Every variable is dense on `unified_time`. | Variables are sparse and carry their own timestamps. |
| Pairing invariant | `values[index]` belongs to `unified_time[index]`. | `values[index]` belongs to `times[index]`. |
| Query parameters | `variables`, `start_time`, and `end_time` are accepted. | Only `max_points` and `quality` are accepted by the backend endpoint. |
| Downsampling | Variables should have `values.length === unified_time.length` after downsampling. | Downsampling keeps a subset of `unified_time`; each variable keeps only points whose timestamps remain in that subset. |

## Verification

Use these checks from the documented working directories:

```bash
cd backend && uv run pytest tests/test_runs_api.py
cd frontend && npm run test:run -- src/lib/validation/__tests__/runs.schema.test.ts
```

Broader PR validation should also run the repository's backend and frontend check
commands before merge.
