'use client';

import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { useCurrentUser } from '@/providers/auth-provider';

/** Jobs per page on the data library table. */
export const INGESTION_PAGE_SIZE = 25;

interface UseIngestionJobsOptions {
  limit?: number;
  offset?: number;
}

/**
 * One page of the workspace's ingestion jobs, newest first, with the total behind it.
 *
 * Keyed on `scopeKey` like every other workspace read, so switching workspace cannot
 * serve the previous one's files out of cache. The previous page is held as placeholder
 * data while the next one loads: paging swaps a table for a skeleton otherwise, and the
 * pagination control would unmount underneath the click that moved it.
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
