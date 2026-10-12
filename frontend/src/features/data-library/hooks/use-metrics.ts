'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { useCurrentUser } from '@/providers/auth-provider';
import { getSortedMetricGroups, groupMetricsByCategory } from '../lib/category-helpers';
import type { MeasurementCategory } from '../types';

interface UseMetricsOptions {
  isAdmin?: boolean;
}

export function useMetrics({ isAdmin = false }: UseMetricsOptions = {}) {
  const { scopeKey } = useCurrentUser();
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<MeasurementCategory | undefined>(undefined);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(true);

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
      },
    ],
    queryFn: () =>
      metricsAPI.list({
        search: searchQuery || undefined,
        measurement_category: categoryFilter,
        include_inactive: effectiveIncludeInactive,
        include_unreviewed: effectiveIncludeUnreviewed,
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
  }, 300);

  return {
    metrics: query.data?.metrics ?? [],
    total: query.data?.total ?? 0,
    groupedMetrics,
    sortedGroups,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    searchQuery,
    setSearchQuery: debouncedSetSearchQuery,
    categoryFilter,
    setCategoryFilter,
    includeInactive,
    setIncludeInactive,
    includeUnreviewed,
    setIncludeUnreviewed,
    refetch: query.refetch,
  };
}
