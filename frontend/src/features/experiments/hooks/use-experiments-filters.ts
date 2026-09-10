'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useDebounce, useDebouncedCallback } from 'use-debounce';
import {
  type ExperimentStatusFilter,
  ExperimentStatusFilterSchema,
} from '@/lib/validation/experiments.schema';

const FIRST_PAGE = 1;

type HistoryMode = 'push' | 'replace';

export interface ExperimentsFilterState {
  searchQuery: string;
  status: ExperimentStatusFilter | null;
}

function toQueryString(filters: ExperimentsFilterState, page: number): string {
  const params = new URLSearchParams();
  if (filters.searchQuery) params.set('search', filters.searchQuery);
  if (filters.status) params.set('status', filters.status);
  if (page > FIRST_PAGE) params.set('page', String(page));
  return params.toString();
}

// The server declares `status` a Literal and 422s anything else, which would replace the
// whole list with an error; an unknown value reads as "all".
function initialStatus(searchParams: URLSearchParams): ExperimentStatusFilter | null {
  const parsed = ExperimentStatusFilterSchema.safeParse(searchParams.get('status'));
  return parsed.success ? parsed.data : null;
}

function initialPage(searchParams: URLSearchParams): number {
  const value = Number(searchParams.get('page'));
  return Number.isInteger(value) && value >= FIRST_PAGE ? value : FIRST_PAGE;
}

function initialFilters(searchParams: URLSearchParams): ExperimentsFilterState {
  return { searchQuery: searchParams.get('search') || '', status: initialStatus(searchParams) };
}

export function useExperimentsFilters() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const [filters, setFilters] = useState<ExperimentsFilterState>(() =>
    initialFilters(searchParams)
  );
  const [page, setPageState] = useState<number>(() => initialPage(searchParams));
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);
  // The query string this hook last wrote or mounted with; any other value came from
  // outside (palette, pasted link, back/forward) and wins.
  const syncedQueryRef = useRef(searchParams.toString());

  const writeUrl = useCallback(
    (queryString: string, history: HistoryMode) => {
      syncedQueryRef.current = queryString;
      const url = queryString ? `${pathname}?${queryString}` : pathname;
      if (history === 'push') router.push(url);
      else router.replace(url);
    },
    [pathname, router]
  );

  // Search edits replace after a pause: a push per keystroke would fill history.
  const writeSearchUrl = useDebouncedCallback(
    (next: ExperimentsFilterState) => writeUrl(toQueryString(next, FIRST_PAGE), 'replace'),
    300
  );

  const queryString = searchParams.toString();
  useEffect(() => {
    if (queryString === syncedQueryRef.current) return;
    writeSearchUrl.cancel();
    syncedQueryRef.current = queryString;
    const params = new URLSearchParams(queryString);
    setFilters(initialFilters(params));
    setPageState(initialPage(params));
  }, [queryString, writeSearchUrl]);

  const setSearchQuery = useCallback(
    (searchQuery: string) => {
      const next = { ...filters, searchQuery };
      setFilters(next);
      setPageState(FIRST_PAGE);
      writeSearchUrl(next);
    },
    [filters, writeSearchUrl]
  );

  const setStatus = useCallback(
    (status: ExperimentStatusFilter | null) => {
      const next = { ...filters, status };
      setFilters(next);
      setPageState(FIRST_PAGE);
      writeSearchUrl.cancel();
      writeUrl(toQueryString(next, FIRST_PAGE), 'replace');
    },
    [filters, writeSearchUrl, writeUrl]
  );

  // Page moves push so Back walks the pages; a pending search write closes over page one
  // and would put the URL back on it.
  const movePage = useCallback(
    (nextPage: number, history: HistoryMode) => {
      setPageState(nextPage);
      writeSearchUrl.cancel();
      writeUrl(toQueryString(filters, nextPage), history);
    },
    [filters, writeSearchUrl, writeUrl]
  );

  const setPage = useCallback((nextPage: number) => movePage(nextPage, 'push'), [movePage]);
  // Replace, not push: pushing a correction of an unusable URL traps Back on this page.
  const correctPage = useCallback((nextPage: number) => movePage(nextPage, 'replace'), [movePage]);

  const clearFilters = useCallback(() => {
    setFilters({ searchQuery: '', status: null });
    setPageState(FIRST_PAGE);
    writeSearchUrl.cancel();
    writeUrl('', 'replace');
  }, [writeSearchUrl, writeUrl]);

  const hasActiveFilters = filters.searchQuery.trim().length > 0 || filters.status !== null;

  return {
    filters,
    debouncedSearch,
    page,
    setSearchQuery,
    setStatus,
    setPage,
    correctPage,
    clearFilters,
    hasActiveFilters,
  };
}
