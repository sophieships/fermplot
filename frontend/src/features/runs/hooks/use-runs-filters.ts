'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo, useState } from 'react';
import { useDebounce, useDebouncedCallback } from 'use-debounce';
import type { RunsFilterState } from '../types';
import { RunStatus } from '../types';

function initialFilters(searchParams: URLSearchParams): RunsFilterState {
  const statusParam = searchParams.get('status');
  const validStatuses = Object.values(RunStatus) as string[];
  const status: RunStatus | 'all' =
    statusParam && validStatuses.includes(statusParam) ? (statusParam as RunStatus) : 'all';
  return {
    status,
    searchQuery: searchParams.get('search') || '',
    program: searchParams.get('program') || '',
    site: searchParams.get('site') || '',
    modelKey: searchParams.get('model') || '',
    anomalyProfile: searchParams.get('anomaly') || '',
    tag: searchParams.get('tag') || '',
    organism: searchParams.get('organism') || '',
    product: searchParams.get('product') || '',
    campaign: searchParams.get('campaign') || '',
  };
}

export function useRunsFilters() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const [filters, setFilters] = useState<RunsFilterState>(() => initialFilters(searchParams));
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);

  const updateUrl = useDebouncedCallback((newFilters: RunsFilterState) => {
    const params = new URLSearchParams();

    if (newFilters.status !== 'all') params.set('status', newFilters.status);
    if (newFilters.searchQuery) params.set('search', newFilters.searchQuery);
    if (newFilters.program) params.set('program', newFilters.program);
    if (newFilters.site) params.set('site', newFilters.site);
    if (newFilters.modelKey) params.set('model', newFilters.modelKey);
    if (newFilters.anomalyProfile) params.set('anomaly', newFilters.anomalyProfile);
    if (newFilters.tag) params.set('tag', newFilters.tag);
    if (newFilters.organism) params.set('organism', newFilters.organism);
    if (newFilters.product) params.set('product', newFilters.product);
    if (newFilters.campaign) params.set('campaign', newFilters.campaign);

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
      program: '',
      site: '',
      modelKey: '',
      anomalyProfile: '',
      tag: '',
      organism: '',
      product: '',
      campaign: '',
    };
    setFilters(clearedFilters);
    router.replace(pathname);
  }, [pathname, router]);

  const hasActiveFilters = useMemo(
    () =>
      filters.status !== 'all' ||
      filters.searchQuery.length > 0 ||
      filters.program.length > 0 ||
      filters.site.length > 0 ||
      filters.modelKey.length > 0 ||
      filters.anomalyProfile.length > 0 ||
      filters.tag.length > 0 ||
      Boolean(filters.organism) ||
      Boolean(filters.product) ||
      Boolean(filters.campaign),
    [filters]
  );

  return {
    filters,
    debouncedSearch,
    updateFilters,
    clearFilters,
    hasActiveFilters,
  };
}
