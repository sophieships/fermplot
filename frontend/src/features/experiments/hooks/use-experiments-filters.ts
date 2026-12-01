'use client';

import { getRouteApi } from '@tanstack/react-router';
import { useCallback } from 'react';
import { useDebounce } from 'use-debounce';
import { FIRST_PAGE, pageFromQuery, useUrlQueryState } from '@/hooks/use-url-query-state';
import {
  type ExperimentStatusFilter,
  ExperimentStatusFilterSchema,
} from '@/lib/validation/experiments.schema';
import type { ExperimentsSearch } from '@/lib/validation/search.schema';

const experimentsRoute = getRouteApi('/_dashboard/experiments');

export interface ExperimentsFilterState {
  searchQuery: string;
  status: ExperimentStatusFilter | null;
}

interface ExperimentsQueryState {
  filters: ExperimentsFilterState;
  page: number;
}

function toQuery({ filters, page }: ExperimentsQueryState): ExperimentsSearch {
  return {
    search: filters.searchQuery || undefined,
    status: filters.status ?? undefined,
    page: page > FIRST_PAGE ? String(page) : undefined,
  };
}

// The server declares `status` a Literal and 422s anything else, which would replace the
// whole list with an error; an unknown value reads as "all".
function initialStatus(status: string | undefined): ExperimentStatusFilter | null {
  const parsed = ExperimentStatusFilterSchema.safeParse(status);
  return parsed.success ? parsed.data : null;
}

function fromQuery(search: ExperimentsSearch): ExperimentsQueryState {
  return {
    filters: {
      searchQuery: search.search || '',
      status: initialStatus(search.status),
    },
    page: pageFromQuery(search.page),
  };
}

export function useExperimentsFilters() {
  // Search edits replace after a pause: a push per keystroke would fill history.
  const { state, commit, commitDebounced, setPage, correctPage } = useUrlQueryState(
    experimentsRoute.useSearch(),
    fromQuery,
    toQuery,
    300
  );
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
