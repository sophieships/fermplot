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

// Query keys embed scopeKey so a workspace switch does not serve the previous workspace's numbers.

// `limit: 1`: both list endpoints return the unpaged `total` beside the page. Quality is
// absent because `/runs/{id}/curation-actions` has no limit parameter.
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
