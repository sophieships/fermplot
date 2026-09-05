import type { RunDataParams } from '@/lib/api/endpoints/runs';
import type { DataRevision } from '@/lib/validation/common.schema';

export const DEFAULT_RUN_DATA_MAX_POINTS = 1000;

// The server's default read is `good,suspect`; naming `bad` is the diagnostic request, and
// it keys its own cache entry through `runDataQueryKey` below.
export const DIAGNOSTIC_QUALITY_PARAM = 'good,suspect,bad';

export interface RunDataSelection extends Omit<RunDataParams, 'rev'> {
  rev: DataRevision;
}

export function runDataQueryKey(scopeKey: string, runId: string, selection: RunDataSelection) {
  return [
    'run-data',
    scopeKey,
    runId,
    selection.rev,
    {
      metrics: selection.metrics ? [...selection.metrics] : null,
      quality: selection.quality ?? null,
      startHours: selection.start_hours ?? null,
      endHours: selection.end_hours ?? null,
      maxPoints: selection.max_points ?? null,
    },
  ] as const;
}

export function runDataRunKey(scopeKey: string, runId: string) {
  return ['run-data', scopeKey, runId] as const;
}
