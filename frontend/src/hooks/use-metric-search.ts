'use client';

import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { type MetricsListParams, metricsAPI, type QuantityKind } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

export const METRIC_PAGE_SIZE = 50;

export function useSelectedMetrics(ids: readonly string[], enabled = true) {
  const { scopeKey } = useCurrentUser();
  const unique = [...new Set(ids.filter(Boolean))].sort();
  const groups = Array.from({ length: Math.ceil(unique.length / 12) }, (_, index) =>
    unique.slice(index * 12, index * 12 + 12)
  );
  const queries = useQueries({
    queries: groups.map((group) => ({
      queryKey: ['selected-metrics', scopeKey, group],
      queryFn: ({ signal }: { signal: AbortSignal }) => responseInputAPI.metrics(group, { signal }),
      enabled,
      retry: retryUnlessRefused,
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

export type MetricSearchFilter = Pick<MetricsListParams, 'response_quantity' | 'species'> & {
  quantity_kind?: QuantityKind;
};

export function useMetricPage(
  search: string,
  offset: number,
  enabled: boolean,
  filter?: MetricSearchFilter
) {
  const { scopeKey } = useCurrentUser();
  const params = {
    search: search.trim() || undefined,
    offset,
    limit: METRIC_PAGE_SIZE,
    include_unreviewed: true,
    quantity_kind: filter?.quantity_kind ? [filter.quantity_kind] : undefined,
    species: filter?.species,
    response_quantity: filter?.response_quantity,
  };
  return useQuery({
    queryKey: ['metric-page', scopeKey, params],
    queryFn: ({ signal }) => metricsAPI.list(params, { signal, cache: 'no-store' }),
    enabled,
    placeholderData: filter ? undefined : keepPreviousData,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}

export function metricQuery(scopeKey: string, code: string) {
  return {
    queryKey: ['metric', scopeKey, code],
    queryFn: () => metricsAPI.get(code),
    retry: retryUnlessRefused,
  };
}

export function useMetricNamesByCode(codes: readonly string[]): ReadonlyMap<string, string> {
  const { scopeKey } = useCurrentUser();
  const unique = [...new Set(codes)].sort();
  const named = useQueries({
    queries: unique.map((code) => metricQuery(scopeKey, code)),
    combine: (results) =>
      results.flatMap((result) =>
        result.data ? [[result.data.code, result.data.display_name] as const] : []
      ),
  });
  return useMemo(() => new Map(named), [named]);
}
