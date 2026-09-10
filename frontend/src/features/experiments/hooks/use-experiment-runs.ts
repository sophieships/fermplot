'use client';

import { useQuery } from '@tanstack/react-query';
import { isExperimentAccessError } from '@/features/experiments/lib/experiment-utils';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { DEFAULT_RUNS_SORT } from '@/features/runs/lib/run-sort';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

// Larger than the Compare cap: the whole set of a comparable experiment fits on page one.
export const EXPERIMENT_RUNS_PAGE_SIZE = 25;

export function useExperimentRuns(experimentId: string, offset: number) {
  const { scopeKey } = useCurrentUser();
  const params: RunsListParams = {
    experiment_id: experimentId,
    limit: EXPERIMENT_RUNS_PAGE_SIZE,
    offset,
    sort: DEFAULT_RUNS_SORT.field,
    order: DEFAULT_RUNS_SORT.order,
  };

  return useQuery({
    queryKey: experimentKeys.runs(scopeKey, experimentId, params),
    queryFn: async ({ signal }) => {
      try {
        return await runsAPI.list(params, { signal });
      } catch (error) {
        if (!signal.aborted) logError(error, { experimentId, operation: 'fetchExperimentRuns' });
        throw error;
      }
    },
    placeholderData: (previousData, previousQuery) =>
      isExperimentAccessError(previousQuery?.state.error) ? undefined : previousData,
    retry: (failureCount, error) => !isExperimentAccessError(error) && failureCount < 1,
  });
}
