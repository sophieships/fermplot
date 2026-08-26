'use client';

import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { ProcessPhase } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

/**
 * A run's phases, for the band behind the curves.
 *
 * Failure-quiet, like the event markers it sits beside: the band is an annotation of the
 * time axis, so a failed read costs the panels their shading and nothing else. A run with
 * no phases and a run whose phases could not be read look the same on the chart, which is
 * why neither claims a phase that is not there.
 */
export function useRunPhases(runId: string, { enabled = true }: { enabled?: boolean } = {}) {
  const { scopeKey } = useCurrentUser();

  const query = useQuery({
    queryKey: ['run-phases', scopeKey, runId],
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

  return query.data as readonly ProcessPhase[] | undefined;
}
