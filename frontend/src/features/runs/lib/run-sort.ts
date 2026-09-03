import type { RunSortField, RunSortOrder } from '@/lib/validation/runs.schema';

export type RunsSort = { field: RunSortField; order: RunSortOrder } | null;

// Sent on every request rather than left to the server's `created_at` default: the header
// paints Started descending. Its own module so the runs view can read it without importing
// the dynamically loaded table.
export const DEFAULT_RUNS_SORT = {
  field: 'start_time',
  order: 'desc',
} as const satisfies NonNullable<RunsSort>;
