'use client';

import { useQuery } from '@tanstack/react-query';
import { isExperimentAccessError } from '@/features/experiments/lib/experiment-utils';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { type ExperimentsListParams, experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export const EXPERIMENTS_PAGE_SIZE = 50;

export function useExperimentList(params: ExperimentsListParams) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: experimentKeys.list(scopeKey, params),
    queryFn: async ({ signal }) => {
      try {
        return await experimentsAPI.list(params, { signal });
      } catch (error) {
        if (!signal.aborted) logError(error, { context: 'useExperimentList' });
        throw error;
      }
    },
    // The previous page stays up while the next one loads; a scope switch remounts the
    // shell, so this never bridges two workspaces.
    placeholderData: (previousData, previousQuery) =>
      isExperimentAccessError(previousQuery?.state.error) ? undefined : previousData,
    retry: (failureCount, error) => !isExperimentAccessError(error) && failureCount < 1,
  });
}
