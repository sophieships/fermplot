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
cd frontend && bun run test:run src/lib/validation/__tests__/runs.schema.test.ts
```

Broader PR validation should also run the repository's backend and frontend check
commands before merge.

## Per-variable min/max downsampling amendment (2026-08-25)

This amendment changes how `max_points` is applied. Everything above still
holds; the notes below say what `max_points` now means and what the response
carries.

- `max_points` caps **each variable independently**. A variable with fewer
  stored samples than `max_points` is returned whole, no matter how densely
  another variable on the same run is sampled. The superseded behaviour
  decimated the `unified_time` union and then kept each variable's points only
  where its timestamp survived, which reduced a 25-point offline series beside a
  50,000-point probe to roughly zero points.
- `unified_time` is now the sorted union of the timestamps actually returned
  across variables. Because each variable is capped on its own axis, that union
  **may exceed `max_points`** — up to `max_points` times the number of
  variables. `max_points` is a per-variable cap, never a cap on `unified_time`.
- Decimation is extrema-preserving min/max bucketing
  (`backend/app/services/downsample.py`). The series is split into equal-count
  buckets and the minimum and maximum of each bucket are kept, along with the
  first and last sample. A single-sample excursion — a DO crash, a pH spike —
  therefore survives.
- Every returned point is still a stored measurement. No value is interpolated,
  averaged, or resampled onto a synthetic grid, so the `sparse`/`interpolation:
  none` posture of the comparison contract holds here too. Measurements with a
  missing or NaN value are dropped before bucketing rather than competing as
  extrema.
- The response says when it reduced data. Each variable carries
  `original_point_count` (stored samples before decimation) and `downsampled`;
  the response carries `downsampled` (true when any variable was reduced) and
  `downsample_method`, which is `"minmax"` exactly when `downsampled` is true
  and `null` otherwise. Schema validators reject a flag that disagrees with the
  counts.
- `GET /api/data/{file_id}/interpolated` is removed. It was the only endpoint
  that fabricated values between samples, it had no caller, and its behaviour
  contradicted the no-interpolation rule above.

### Enforcement (amended)

| Surface | Where | What it enforces |
| --- | --- | --- |
| Downsampler | `backend/app/services/downsample.py` (`downsample_series`) | Output is at most `max_points` real samples, sorted ascending, retaining the first, last, global minimum and global maximum; missing values are dropped, never interpolated. |
| Backend schema | `backend/app/schemas/runs.py` (`RunDataVariable`, `RunDataResponse`) | Adds `original_point_count` >= returned points, `downsampled` consistent with those counts, and `downsample_method` set when and only when the response is downsampled — on top of the length, ordering and `unified_time` membership rules above. |
| Backend endpoint | `backend/app/api/endpoints/runs.py` (`/runs/{run_id}/data`) | Applies `max_points` per variable through `downsample_series` and rebuilds `unified_time` from the kept timestamps. |
| Frontend validation | `frontend/src/lib/validation/runs.schema.ts` | Accepts the new fields as optional, so a response predating this amendment still parses. |
| Run detail UI | `frontend/src/features/runs/components/data-tab.tsx` | Shows a notice with the returned and original counts when and only when `downsampled` is true. |

### Verification (amended)

```bash
cd backend && uv run pytest tests/test_downsample.py tests/test_runs_api.py
cd frontend && bun run test:run src/lib/validation/__tests__/runs.schema.test.ts
```
