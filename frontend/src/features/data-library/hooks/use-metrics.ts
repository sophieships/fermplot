"use client";

import { useState, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useDebouncedCallback } from 'use-debounce';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { groupMetricsByCategory, getSortedMetricGroups } from '../lib/category-helpers';
import type { MeasurementCategory } from '../types';

export function useMetrics() {
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<MeasurementCategory | undefined>(undefined);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(false);

  const query = useQuery({
    queryKey: [
      'metrics',
      {
        search: searchQuery || undefined,
        category: categoryFilter,
        includeInactive,
        includeUnreviewed,
      },
    ],
    queryFn: () =>
      metricsAPI.list({
        search: searchQuery || undefined,
        measurement_category: categoryFilter,
        include_inactive: includeInactive,
        include_unreviewed: includeUnreviewed,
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
