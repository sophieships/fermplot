'use client';

import { useQuery } from '@tanstack/react-query';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { assayResultsAPI } from '@/lib/api/endpoints/samples';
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
    queryFn: async () => (await assayResultsAPI.listRun(runId, { limit: 1 })).total,
  });

  const mappings = useQuery({
    queryKey: ['run-mapping-count', scopeKey, runId],
    queryFn: async () => (await metricMappingsAPI.listForRun(runId, { limit: 1 })).total,
  });

  return { assays: assays.data, mappings: mappings.data };
}
