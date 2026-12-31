import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { useCurrentUser } from '@/providers/auth-provider';
import { getSortedMetricGroups, groupMetricsByCategory } from '../lib/category-helpers';
import type { MeasurementCategory } from '../types';

export const METRIC_LIBRARY_PAGE_SIZE = 50;

interface UseMetricsOptions {
  isAdmin?: boolean;
}

export function useMetrics({ isAdmin = false }: UseMetricsOptions = {}) {
  const { scopeKey } = useCurrentUser();
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<MeasurementCategory | undefined>(undefined);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(true);
  const [offset, setOffset] = useState(0);

  const effectiveIncludeInactive = isAdmin && includeInactive;
  const effectiveIncludeUnreviewed = isAdmin ? includeUnreviewed : true;

  const query = useQuery({
    queryKey: [
      'metrics',
      scopeKey,
      {
        search: searchQuery || undefined,
        category: categoryFilter,
        includeInactive: effectiveIncludeInactive,
        includeUnreviewed: effectiveIncludeUnreviewed,
        offset,
      },
    ],
    queryFn: () =>
      metricsAPI.list({
        search: searchQuery || undefined,
        measurement_category: categoryFilter,
        include_inactive: effectiveIncludeInactive,
        include_unreviewed: effectiveIncludeUnreviewed,
        limit: METRIC_LIBRARY_PAGE_SIZE,
        offset,
      }),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey ? previous : undefined,
  });

  const groupedMetrics = useMemo(
    () => groupMetricsByCategory(query.data?.metrics ?? []),
    [query.data?.metrics]
  );

  const sortedGroups = useMemo(() => getSortedMetricGroups(groupedMetrics), [groupedMetrics]);

  const debouncedSetSearchQuery = useDebouncedCallback((value: string) => {
    setSearchQuery(value);
    setOffset(0);
  }, 300);

  return {
    metrics: query.data?.metrics ?? [],
    approvedCodes: query.data?.approved_codes ?? [],
    total: query.data?.total ?? 0,
    offset,
    setOffset,
    groupedMetrics,
    sortedGroups,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    searchQuery,
    setSearchQuery: debouncedSetSearchQuery,
    categoryFilter,
    setCategoryFilter: (category: MeasurementCategory | undefined) => {
      setCategoryFilter(category);
      setOffset(0);
    },
    includeInactive,
    setIncludeInactive: (include: boolean) => {
      setIncludeInactive(include);
      setOffset(0);
    },
    includeUnreviewed,
    setIncludeUnreviewed: (include: boolean) => {
      setIncludeUnreviewed(include);
      setOffset(0);
    },
    refetch: query.refetch,
  };
}
