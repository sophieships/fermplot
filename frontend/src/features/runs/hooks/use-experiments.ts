'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey so a workspace switch does not serve the previous workspace's names.

export function useExperiment(experimentId: string | null | undefined) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId],
    queryFn: async () => {
      try {
        return await experimentsAPI.get(experimentId!);
      } catch (error) {
        logError(error, { experimentId, operation: 'fetchExperiment' });
        throw error;
      }
    },
    enabled: Boolean(experimentId),
  });
}
