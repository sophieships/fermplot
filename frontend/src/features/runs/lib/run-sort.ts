import type { RunSortField, RunSortOrder } from '@/lib/validation/runs.schema';

/** The order the list is in, or `null` for the list's own default. */
export type RunsSort = { field: RunSortField; order: RunSortOrder } | null;

/**
 * The order a list with nothing in `?sort=` is in.
 *
 * Started descending, per the runs-list spec — "sort state is visible, never inferred",
 * so the default has to be a column the header can point at. It is sent on every request
 * rather than left to the server's own `created_at` default: a header that paints Started
 * descending over rows ordered by import time is a visible lie. Runs with no absolute
 * start sink to the end (`nullslast`, `backend/app/api/endpoints/runs.py`), which is where
 * rows that have nothing to say about the ordering belong.
 *
 * Its own module so the runs view can read it without importing the table, which is
 * dynamically loaded precisely to keep it off every other route.
 */
export const DEFAULT_RUNS_SORT = {
  field: 'start_time',
  order: 'desc',
} as const satisfies NonNullable<RunsSort>;
