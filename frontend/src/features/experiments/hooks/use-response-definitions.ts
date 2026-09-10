'use client';

import { useQuery } from '@tanstack/react-query';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';
import { RESPONSE_PAGE_SIZE } from '../lib/response-drafts';

export function useResponseDefinitions(
  id: string,
  offset: number,
  includeRetired: boolean,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const params = { offset, limit: RESPONSE_PAGE_SIZE, include_retired: includeRetired };
  return useQuery({
    queryKey: ['experiment', scopeKey, id, 'responses', params],
    queryFn: ({ signal }) => experimentResponsesAPI.list(id, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
  });
}
