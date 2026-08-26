'use client';

import { useQuery } from '@tanstack/react-query';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { assayResultsAPI } from '@/lib/api/endpoints/samples';
import { logError } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export interface RunTabCounts {
  assays?: number;
  mappings?: number;
}

// Query keys embed scopeKey (`auth-provider.tsx`) for the same reason every other run key
// does: these totals are workspace-owned, so a workspace switch must not serve the
// previous workspace's numbers.

/**
 * The totals the tab strip reports without being opened.
 *
 * `limit: 1` is the whole trick — both list endpoints return the unpaged `total` beside
 * the page, so a count costs one row rather than the tab's own full read. Only the counts
 * that can be bought that way are here: the Quality tab's flags come from
 * `/runs/{id}/curation-actions`, which has no limit parameter and would mean fetching
 * every action on the run to print a number above it.
 *
 * A failed count is simply absent — the tab label loses its number and nothing else. The
 * tab itself reports its own failures, with a retry.
 */
export function useRunTabCounts(runId: string): RunTabCounts {
  const { scopeKey } = useCurrentUser();

  const assays = useQuery({
    queryKey: ['run-assay-count', scopeKey, runId],
    queryFn: async () => {
      try {
        return (await assayResultsAPI.listRun(runId, { limit: 1 })).total;
      } catch (error) {
        logError(error, { runId, operation: 'fetchAssayCount' });
        throw error;
      }
    },
  });

  const mappings = useQuery({
    queryKey: ['run-mapping-count', scopeKey, runId],
    queryFn: async () => {
      try {
        return (await metricMappingsAPI.listForRun(runId, { limit: 1 })).total;
      } catch (error) {
        logError(error, { runId, operation: 'fetchMappingCount' });
        throw error;
      }
    },
  });

  return { assays: assays.data, mappings: mappings.data };
}
