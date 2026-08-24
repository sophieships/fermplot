'use client';

import { useQuery } from '@tanstack/react-query';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { useCurrentUser } from '@/providers/auth-provider';

/** Jobs listed on the data library page. One screenful; the run pages own the rest. */
export const INGESTION_PAGE_SIZE = 25;

/**
 * The workspace's ingestion jobs, newest first.
 *
 * Keyed on `scopeKey` like every other workspace read, so switching workspace cannot
 * serve the previous one's files out of cache.
 */
export function useIngestionJobs(limit: number = INGESTION_PAGE_SIZE) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['data-library', scopeKey, 'ingestions', { limit }],
    queryFn: ({ signal }) => ingestionsAPI.list({ limit }, { signal }),
  });
}
