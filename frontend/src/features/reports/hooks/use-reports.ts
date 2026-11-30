'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { reportKeys } from '@/lib/report-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';

export function useReportPages() {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery({
    queryKey: reportKeys.list(scopeKey),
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
    queryKey: reportKeys.detail(scopeKey, id),
    enabled: !isSwitching,
    queryFn: ({ signal }) => reportsAPI.get(id, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
}
