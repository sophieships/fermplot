'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { getSortedMetricGroups, groupMetricsByCategory } from '../lib/category-helpers';
import type { MeasurementCategory } from '../types';

interface UseMetricsOptions {
  isAdmin?: boolean;
}

export function useMetrics({ isAdmin = false }: UseMetricsOptions = {}) {
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<MeasurementCategory | undefined>(undefined);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(false);
  const effectiveIncludeInactive = isAdmin ? includeInactive : false;
  const effectiveIncludeUnreviewed = isAdmin ? includeUnreviewed : false;

  useEffect(() => {
    if (!isAdmin && (includeInactive || includeUnreviewed)) {
      setIncludeInactive(false);
      setIncludeUnreviewed(false);
    }
  }, [isAdmin, includeInactive, includeUnreviewed]);

  const query = useQuery({
    queryKey: [
      'metrics',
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
  });

  const groupedMetrics = useMemo(() => {
    return groupMetricsByCategory(query.data?.metrics ?? []);
  }, [query.data?.metrics]);

  const sortedGroups = useMemo(() => {
    return getSortedMetricGroups(groupedMetrics);
  }, [groupedMetrics]);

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
