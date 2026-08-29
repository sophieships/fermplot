import type { RunDataParams } from '@/lib/api/endpoints/runs';
import type { DataRevision } from '@/lib/validation/common.schema';

export interface RunDataSelection extends Omit<RunDataParams, 'rev'> {
  rev: DataRevision;
}

/** A stable private-cache identity for exactly one run-data representation. */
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
