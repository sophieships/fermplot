import { useQuery } from '@tanstack/react-query';
import { createContext, useCallback, useEffect, useMemo } from 'react';
import { type IngestionJobListItem, ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAccessRefusal } from '@/lib/api/errors';
import {
  MAX_FAILED_STATUS_READS,
  OPEN_JOB_STATUSES,
  pollingFailureDelay,
  pollingSuccessDelay,
} from '@/lib/ingestion-polling';
import { useCurrentUser } from '@/providers/auth-provider';

export const RecentJobs = createContext<readonly IngestionJobListItem[]>([]);
export const INGESTION_PAGE_SIZE = 25;

interface UseIngestionJobsOptions {
  limit?: number;
  offset?: number;
  refreshKey?: number;
  search?: string;
  enabled?: boolean;
}

/**
 * One page of ingestion jobs, keyed on `scopeKey`. The previous page is placeholder data
 * so the pagination control does not unmount under the click that moved it.
 */
export function useIngestionJobs({
  limit = INGESTION_PAGE_SIZE,
  offset = 0,
  refreshKey = 0,
  search,
  enabled = true,
}: UseIngestionJobsOptions = {}) {
  const { scopeKey } = useCurrentUser();

  const cadence = useMemo(
    () => ({ delay: 1000, successes: 0, failures: 0, paused: false }),
    // Every list identity owns its retry budget and cancellation boundary.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [scopeKey, limit, offset, refreshKey, search]
  );
  const query = useQuery({
    queryKey: [
      'data-library',
      scopeKey,
      'ingestions',
      { limit, offset, refreshKey, search },
    ] as const,
    enabled,
    queryFn: async ({ signal }) => {
      try {
        const data = await ingestionsAPI.list({ limit, offset, search }, { signal });
        if (!signal.aborted) {
          cadence.failures = 0;
          cadence.paused = false;
          cadence.delay = pollingSuccessDelay(++cadence.successes);
        }
        return data;
      } catch (error) {
        if (!signal.aborted) {
          cadence.failures += 1;
          cadence.paused = isAccessRefusal(error) || cadence.failures >= MAX_FAILED_STATUS_READS;
          cadence.delay = pollingFailureDelay(cadence.failures);
        }
        throw error;
      }
    },
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previousQuery.queryKey[3].search === search
        ? previous
        : undefined,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: (current) => {
      if (cadence.paused) return false;
      if (
        current.state.error ||
        current.state.data?.jobs.some((job) => OPEN_JOB_STATUSES.has(job.status))
      ) {
        return cadence.delay;
      }
      return false;
    },
  });

  const { refetch } = query;
  useEffect(() => {
    if (!enabled) return;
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
  }, [cadence, enabled, refetch]);

  const retry = useCallback(() => {
    cadence.failures = 0;
    cadence.paused = false;
    void refetch();
  }, [cadence, refetch]);

  return { ...query, retry };
}
