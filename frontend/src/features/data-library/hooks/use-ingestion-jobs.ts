'use client';

import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { useCurrentUser } from '@/providers/auth-provider';

export const INGESTION_PAGE_SIZE = 25;

interface UseIngestionJobsOptions {
  limit?: number;
  offset?: number;
}

/**
 * One page of ingestion jobs, keyed on `scopeKey`. The previous page is placeholder data
 * so the pagination control does not unmount under the click that moved it.
 */
export function useIngestionJobs({
  limit = INGESTION_PAGE_SIZE,
  offset = 0,
}: UseIngestionJobsOptions = {}) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['data-library', scopeKey, 'ingestions', { limit, offset }],
    queryFn: ({ signal }) => ingestionsAPI.list({ limit, offset }, { signal }),
    placeholderData: keepPreviousData,
  });
}
