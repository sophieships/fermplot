'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import type { RunsFilterState, RunView } from '../types';
import { RunStatus } from '../types';

export function useRunsFilters(runs: RunView[]) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const [filters, setFilters] = useState<RunsFilterState>(() => {
    const statusParam = searchParams.get('status');
    const validStatuses = Object.values(RunStatus) as string[];
    const status: RunStatus | 'all' =
      statusParam && validStatuses.includes(statusParam) ? (statusParam as RunStatus) : 'all';
    return {
      status,
      searchQuery: searchParams.get('search') || '',
    };
  });

  const updateUrl = useDebouncedCallback((newFilters: RunsFilterState) => {
    const params = new URLSearchParams();

    if (newFilters.status !== 'all') params.set('status', newFilters.status);
    if (newFilters.searchQuery) params.set('search', newFilters.searchQuery);

    const queryString = params.toString();
    const url = queryString ? `${pathname}?${queryString}` : pathname;

    router.replace(url);
  }, 300);

  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) => {
      const newFilters = { ...filters, ...partialFilters };
      setFilters(newFilters);
      updateUrl(newFilters);
    },
    [filters, updateUrl]
  );

  const clearFilters = useCallback(() => {
    const clearedFilters: RunsFilterState = {
      status: 'all',
      searchQuery: '',
    };
    setFilters(clearedFilters);
    router.replace(pathname);
  }, [pathname, router]);

  const filteredRuns = useMemo(() => {
    return runs.filter((run) => {
      if (filters.status !== 'all' && run.status !== filters.status) return false;

      if (filters.searchQuery) {
        const query = filters.searchQuery.toLowerCase();
        const searchableText = [run.name, run.status, run.experimentId || '']
          .join(' ')
          .toLowerCase();

        if (!searchableText.includes(query)) return false;
      }

      return true;
    });
  }, [runs, filters]);

  const hasActiveFilters = useMemo(
    () => filters.status !== 'all' || filters.searchQuery.length > 0,
    [filters]
  );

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
