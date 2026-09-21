'use client';

import { useCallback } from 'react';
import { useDebounce } from 'use-debounce';
import { FIRST_PAGE, pageFromQuery, useUrlQueryState } from '@/hooks/use-url-query-state';
import {
  type ExperimentStatusFilter,
  ExperimentStatusFilterSchema,
} from '@/lib/validation/experiments.schema';

export interface ExperimentsFilterState {
  searchQuery: string;
  status: ExperimentStatusFilter | null;
}

interface ExperimentsQueryState {
  filters: ExperimentsFilterState;
  page: number;
}

function toQueryString({ filters, page }: ExperimentsQueryState): string {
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

function fromQuery(searchParams: URLSearchParams): ExperimentsQueryState {
  return {
    filters: {
      searchQuery: searchParams.get('search') || '',
      status: initialStatus(searchParams),
    },
    page: pageFromQuery(searchParams),
  };
}

export function useExperimentsFilters() {
  // Search edits replace after a pause: a push per keystroke would fill history.
  const { state, commit, commitDebounced } = useUrlQueryState(fromQuery, toQueryString, 300);
  const { filters, page } = state;
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);

  const setSearchQuery = useCallback(
    (searchQuery: string) =>
      commitDebounced((current) => ({
        filters: { ...current.filters, searchQuery },
        page: FIRST_PAGE,
      })),
    [commitDebounced]
  );

  const setStatus = useCallback(
    (status: ExperimentStatusFilter | null) =>
      commit(
        (current) => ({ filters: { ...current.filters, status }, page: FIRST_PAGE }),
        'replace'
      ),
    [commit]
  );

  // Page moves push so Back walks the pages.
  const setPage = useCallback(
    (nextPage: number) => commit((current) => ({ ...current, page: nextPage }), 'push'),
    [commit]
  );

  // Replace, not push: pushing a correction of an unusable URL traps Back on this page.
  const correctPage = useCallback(
    (nextPage: number) => commit((current) => ({ ...current, page: nextPage }), 'replace'),
    [commit]
  );

  const clearFilters = useCallback(
    () =>
      commit(() => ({ filters: { searchQuery: '', status: null }, page: FIRST_PAGE }), 'replace'),
    [commit]
  );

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
