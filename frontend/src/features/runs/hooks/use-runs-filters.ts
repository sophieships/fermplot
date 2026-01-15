'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import type { CellLineType, ProcessControlType, Run, RunStatus, RunsFilterState } from '../types';

export function useRunsFilters(runs: Run[]) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Initialize filter state from URL params
  const [filters, setFilters] = useState<RunsFilterState>(() => {
    return {
      status: (searchParams.get('status') as RunStatus) || 'all',
      cellLine: (searchParams.get('cellLine') as CellLineType) || 'all',
      processControl: (searchParams.get('processControl') as ProcessControlType) || 'all',
      searchQuery: searchParams.get('search') || '',
    };
  });

  // Update URL when filters change
  const updateUrl = useDebouncedCallback((newFilters: RunsFilterState) => {
    const params = new URLSearchParams();

    if (newFilters.status !== 'all') params.set('status', newFilters.status);
    if (newFilters.cellLine !== 'all') params.set('cellLine', newFilters.cellLine);
    if (newFilters.processControl !== 'all')
      params.set('processControl', newFilters.processControl);
    if (newFilters.searchQuery) params.set('search', newFilters.searchQuery);

    const queryString = params.toString();
    const url = queryString ? `${pathname}?${queryString}` : pathname;

    router.replace(url);
  }, 300);

  // Update filters and URL
  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) => {
      const newFilters = { ...filters, ...partialFilters };
      setFilters(newFilters);
      updateUrl(newFilters);
    },
    [filters, updateUrl]
  );

  // Clear all filters
  const clearFilters = useCallback(() => {
    const clearedFilters: RunsFilterState = {
      status: 'all',
      cellLine: 'all',
      processControl: 'all',
      searchQuery: '',
    };
    setFilters(clearedFilters);
    router.replace(pathname);
  }, [pathname, router]);

  // Apply filters to runs
  const filteredRuns = useMemo(() => {
    return runs.filter((run) => {
      // Status filter
      if (filters.status !== 'all' && run.status !== filters.status) {
        return false;
      }

      // Cell line filter
      if (filters.cellLine !== 'all' && run.cellLine !== filters.cellLine) {
        return false;
      }

      // Process control filter
      if (filters.processControl !== 'all' && run.processControl !== filters.processControl) {
        return false;
      }

      // Search query
      if (filters.searchQuery) {
        const query = filters.searchQuery.toLowerCase();
        const searchableText = [
          run.runNumber,
          run.experimentName,
          run.status,
          run.cellLine,
          run.metadata?.operator || '',
          run.metadata?.notes || '',
          ...(run.metadata?.tags || []),
        ]
          .join(' ')
          .toLowerCase();

        if (!searchableText.includes(query)) {
          return false;
        }
      }

      return true;
    });
  }, [runs, filters]);

  // Check if any filters are active
  const hasActiveFilters = useMemo(() => {
    return (
      filters.status !== 'all' ||
      filters.cellLine !== 'all' ||
      filters.processControl !== 'all' ||
      filters.searchQuery.length > 0
    );
  }, [filters]);

  return {
    filters,
    updateFilters,
    clearFilters,
    filteredRuns,
    hasActiveFilters,
    totalCount: runs.length,
    filteredCount: filteredRuns.length,
  };
}
