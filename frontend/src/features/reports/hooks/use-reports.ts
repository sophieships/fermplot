'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { pollingFailureDelay } from '@/features/upload/ingestion-polling';
import { reportsAPI, reportExportsAPI } from '@/lib/api/endpoints/reports';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';

export function useReportPages() {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery({
    queryKey: ['reports', scopeKey],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => reportsAPI.list({ cursor: pageParam }, { signal }),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
}
export function useReport(id: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['report', scopeKey, id],
    enabled: !isSwitching,
    queryFn: ({ signal }) => reportsAPI.get(id, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
}
function isTransient(error: unknown): boolean {
  if (isNetworkError(error) || isTimeoutError(error)) return true;
  return isAPIError(error) && (error.status >= 500 || error.status === 429);
}

export function useReportExport(id: string | null) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['report-export', scopeKey, id],
    enabled: id !== null && !isSwitching,
    queryFn: ({ signal }) => reportExportsAPI.get(id!, { signal }),
    refetchInterval: (query) => {
      if (query.state.error) return false;
      const state = query.state.data?.state;
      return state === 'queued' || state === 'running' ? 2000 : false;
    },
    staleTime: 0,
    gcTime: 0,
    retry: (_failures, error) => isTransient(error),
    retryDelay: (failures) => pollingFailureDelay(failures + 1),
  });
}
