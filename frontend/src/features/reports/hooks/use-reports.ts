'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { pollingFailureDelay } from '@/features/upload/ingestion-polling';
import { reportsAPI, reportExportsAPI } from '@/lib/api/endpoints/reports';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';
import { OpenReportExportStateSchema } from '@/lib/validation/report-exports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { reportKeys } from '../lib/query-keys';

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
function isTransient(error: unknown): boolean {
  if (isNetworkError(error) || isTimeoutError(error)) return true;
  return isAPIError(error) && (error.status >= 500 || error.status === 429);
}

const MAX_FAILED_STATUS_READS = 10;

const OPEN_EXPORT_STATES = OpenReportExportStateSchema.options;

export function useOpenReportExport(publicationId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: reportKeys.exports(scopeKey, publicationId, OPEN_EXPORT_STATES),
    enabled: !isSwitching,
    queryFn: async ({ signal }) =>
      (
        await reportExportsAPI.list(
          publicationId,
          { state: OPEN_EXPORT_STATES, limit: 1 },
          { signal }
        )
      ).items[0]?.id ?? null,
    // Read once per mount: a refetch after the export ends would drop the result it is showing.
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
}

export function useReportExport(id: string | null) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: reportKeys.export(scopeKey, id),
    enabled: id !== null && !isSwitching,
    queryFn: ({ signal }) => reportExportsAPI.get(id!, { signal }),
    refetchInterval: (query) => {
      if (query.state.error) return false;
      return OpenReportExportStateSchema.safeParse(query.state.data?.state).success ? 2000 : false;
    },
    staleTime: 0,
    gcTime: 0,
    retry: (failures, error) => failures < MAX_FAILED_STATUS_READS - 1 && isTransient(error),
    retryDelay: (failures) => pollingFailureDelay(failures + 1),
  });
}
