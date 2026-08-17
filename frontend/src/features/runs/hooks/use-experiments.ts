'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`${principal.id}:${active_workspace.id}`) for the same reason
// the runs and analysis ones do: experiments are workspace-owned, so a workspace switch
// must not serve the previous workspace's names.

/**
 * One experiment, or nothing while there is no id to read.
 *
 * Callers render a fallback rather than an error state, so the failure is not surfaced
 * here — but it is logged, since a 404 on this read means a run points at an experiment
 * the active workspace cannot see, which is a data-visibility fact an operator needs.
 */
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
