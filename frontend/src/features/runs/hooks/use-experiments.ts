'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`auth-provider.tsx`, principal and active workspace, or
// `anonymous`) for the same reason the analysis and dashboard keys do: experiments are
// workspace-owned, so a workspace switch must not serve the previous workspace's names.

/**
 * One experiment, or nothing while there is no id to read.
 *
 * Callers render a fallback rather than an error state, so a failure is not surfaced here.
 * It is still logged: the composite FK means a visible run's experiment is visible too, so
 * a 404 here is a stale id (the experiment was deleted between the two reads, nulling
 * `runs.experiment_id`) or a fault — never the ordinary case, and worth a record.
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
