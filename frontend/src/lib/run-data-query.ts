import type { RunDataParams } from '@/lib/api/endpoints/runs';
import { DIAGNOSTIC_QUALITY_FILTER, qualityParam } from '@/lib/quality';
import type { DataRevision } from '@/lib/validation/common.schema';
import { LIVE_SERIES_REPRESENTATION } from '@/lib/validation/runs.schema';

export const DEFAULT_RUN_DATA_MAX_POINTS = 1000;

export const DIAGNOSTIC_QUALITY_PARAM = qualityParam(DIAGNOSTIC_QUALITY_FILTER);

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
      seriesRepresentation: LIVE_SERIES_REPRESENTATION,
      catalog: selection.catalog ?? null,
      release: selection.release ?? null,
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
