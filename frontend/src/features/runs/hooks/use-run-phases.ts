'use client';

import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export function useRunPhases(runId: string, dataRevision: string, { enabled = true }: { enabled?: boolean } = {}) {
  const { scopeKey } = useCurrentUser();

  const query = useQuery({
    queryKey: ['run-phases', scopeKey, runId, dataRevision],
    queryFn: async () => {
      try {
        return (await runsAPI.getPhases(runId)).phases;
      } catch (error) {
        logError(error, { runId, operation: 'fetchRunPhases' });
        throw error;
      }
    },
    enabled,
  });

  return query.data;
}
