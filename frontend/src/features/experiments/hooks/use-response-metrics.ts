'use client';

import { useQueries, useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { useCurrentUser } from '@/providers/auth-provider';
import { isExperimentAccessError } from '../lib/experiment-utils';

const retry = (attempt: number, error: unknown) => !isExperimentAccessError(error) && attempt < 1;
export function useSelectedResponseMetrics(ids: readonly string[], enabled = true) {
  const { scopeKey } = useCurrentUser();
  const unique = [...new Set(ids.filter(Boolean))].sort();
  const groups = Array.from({ length: Math.ceil(unique.length / 12) }, (_, index) =>
    unique.slice(index * 12, index * 12 + 12)
  );
  const queries = useQueries({
    queries: groups.map((group) => ({
      queryKey: ['response-selected-metrics', scopeKey, group],
      queryFn: ({ signal }: { signal: AbortSignal }) => responseInputAPI.metrics(group, { signal }),
      enabled,
      retry,
      staleTime: 0,
      gcTime: 0,
    })),
  });
  return {
    data: queries.flatMap((query) =>
      !query.error && !query.isFetching ? (query.data?.metrics ?? []) : []
    ),
    loading: queries.some((query) => query.isPending || query.isFetching),
    error: queries.find((query) => query.error)?.error,
    refetch: () => Promise.all(queries.map((query) => query.refetch())),
  };
}
export function useResponseMetricPage(search: string, offset: number, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const params = {
    search: search.trim() || undefined,
    offset,
    limit: 50,
    include_unreviewed: true,
  };
  return useQuery({
    queryKey: ['response-metric-page', scopeKey, params],
    queryFn: ({ signal }) => metricsAPI.list(params, { signal, cache: 'no-store' }),
    enabled,
    retry,
    staleTime: 0,
    gcTime: 0,
  });
}
