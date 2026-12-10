import { queryOptions } from '@tanstack/react-query';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { retryUnlessRefused } from '@/lib/query-client';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

async function listExperimentTreatments(experimentId: string, signal: AbortSignal) {
  const treatments: components['schemas']['TreatmentRead'][] = [];
  let total = 0;
  do {
    const page = await openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/treatments',
      {
        params: {
          path: { experiment_id: experimentId },
          query: { limit: 200, offset: treatments.length },
        },
      },
      { signal }
    );
    treatments.push(...page.treatments);
    total = page.total;
    if (page.treatments.length === 0) break;
  } while (treatments.length < total);
  return treatments;
}

export function experimentTreatmentsQueryOptions(scopeKey: string, experimentId: string) {
  return queryOptions({
    queryKey: [...experimentKeys.detail(scopeKey, experimentId), 'design', 'treatments'],
    queryFn: ({ signal }) => listExperimentTreatments(experimentId, signal),
    retry: retryUnlessRefused,
  });
}
