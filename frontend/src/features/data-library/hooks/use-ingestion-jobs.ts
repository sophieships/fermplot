'use client';

import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo } from 'react';
import {
  MAX_FAILED_STATUS_READS,
  pollingFailureDelay,
  TERMINAL_JOB_STATUSES,
} from '@/features/upload/ingestion-polling';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAccessRefusal } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';

export const INGESTION_PAGE_SIZE = 25;

interface UseIngestionJobsOptions {
  limit?: number;
  offset?: number;
  refreshKey?: number;
}

/**
 * One page of ingestion jobs, keyed on `scopeKey`. The previous page is placeholder data
 * so the pagination control does not unmount under the click that moved it.
 */
export function useIngestionJobs({
  limit = INGESTION_PAGE_SIZE,
  offset = 0,
  refreshKey = 0,
}: UseIngestionJobsOptions = {}) {
  const { scopeKey } = useCurrentUser();

  const cadence = useMemo(
    () => ({ delay: 1000, successes: 0, failures: 0, paused: false }),
    // Every list identity owns its retry budget and cancellation boundary.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [scopeKey, limit, offset, refreshKey]
  );
  const query = useQuery({
    queryKey: ['data-library', scopeKey, 'ingestions', { limit, offset, refreshKey }],
    queryFn: async ({ signal }) => {
      try {
        const data = await ingestionsAPI.list({ limit, offset }, { signal });
        if (!signal.aborted) {
          cadence.failures = 0;
          cadence.paused = false;
          cadence.delay = Math.min(1000 * 2 ** Math.min(cadence.successes++, 3), 5000);
        }
        return data;
      } catch (error) {
        if (!signal.aborted) {
          cadence.failures += 1;
          cadence.paused =
            isAccessRefusal(error) || cadence.failures >= MAX_FAILED_STATUS_READS;
          cadence.delay = pollingFailureDelay(cadence.failures);
        }
        throw error;
      }
    },
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey ? previous : undefined,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: (current) => {
      if (cadence.paused) return false;
      if (
        current.state.error ||
        current.state.data?.jobs.some((job) => !TERMINAL_JOB_STATUSES.has(job.status))
      ) {
        return cadence.delay;
      }
      return false;
    },
  });

  const { refetch } = query;
  useEffect(() => {
    const refresh = () => {
      if (!cadence.paused && document.visibilityState !== 'hidden')
        void refetch({ cancelRefetch: false });
    };
    // Explicit because the shared QueryClient disables focus refresh globally.
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.removeEventListener('focus', refresh);
      window.removeEventListener('online', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [cadence, refetch]);

  const retry = useCallback(() => {
    cadence.failures = 0;
    cadence.paused = false;
    void refetch();
  }, [cadence, refetch]);

  return { ...query, retry };
}
