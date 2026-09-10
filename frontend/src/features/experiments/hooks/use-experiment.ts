'use client';

import { useQuery } from '@tanstack/react-query';
import { isExperimentAccessError } from '@/features/experiments/lib/experiment-utils';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export function isExperimentNotFound(error: unknown): boolean {
  return isAPIError(error) && error.status === 404;
}

export function useExperiment(experimentId: string | null | undefined) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: experimentKeys.detail(scopeKey, experimentId),
    queryFn: async ({ signal }) => {
      try {
        return await experimentsAPI.get(experimentId!, { signal });
      } catch (error) {
        if (!signal.aborted) logError(error, { experimentId, operation: 'fetchExperiment' });
        throw error;
      }
    },
    enabled: Boolean(experimentId),
    retry: (failureCount, error) => !isExperimentAccessError(error) && failureCount < 1,
  });
}
