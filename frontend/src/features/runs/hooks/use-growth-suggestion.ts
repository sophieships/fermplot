import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

export function useGrowthSuggestion(
  runId: string,
  dataRevision: DataRevision,
  catalogFingerprint: string,
  selection: { metricId: string | null; includeSuspect: boolean }
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: runKeys.growthSuggestion(
      scopeKey,
      runId,
      dataRevision,
      catalogFingerprint,
      selection
    ),
    queryFn: ({ signal }) =>
      runsAPI.growthSuggestion(
        runId,
        {
          metric_id: selection.metricId ?? undefined,
          quality: selection.includeSuspect ? 'good,suspect' : 'good',
        },
        { signal }
      ),
  });
}
