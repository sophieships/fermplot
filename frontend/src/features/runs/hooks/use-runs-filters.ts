'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDebounce, useDebouncedCallback } from 'use-debounce';
import { UuidSchema } from '@/lib/validation/common.schema';
import {
  type RunSortField,
  RunSortFieldSchema,
  type RunSortOrder,
  RunSortOrderSchema,
} from '@/lib/validation/runs.schema';
import {
  METRIC_COLUMNS_PARAM,
  type MetricColumn,
  parseMetricColumns,
  readStoredMetricColumns,
  serialiseMetricColumns,
  storeMetricColumns,
} from '../lib/metric-columns';
import { hasActiveFilters as computeHasActiveFilters } from '../lib/run-filters';
import type { RunsFilterState } from '../types';
import { EMPTY_RUN_FILTERS, RunStatus } from '../types';

const FIRST_PAGE = 1;

type HistoryMode = 'push' | 'replace';

export type RunSortState = { field: RunSortField; order: RunSortOrder } | null;

function filtersToQueryString(
  filters: RunsFilterState,
  page: number,
  sort: RunSortState,
  metricColumns: readonly MetricColumn[] = []
): string {
  const params = new URLSearchParams();

  for (const status of filters.status) params.append('status', status);
  if (filters.searchQuery) params.set('search', filters.searchQuery);
  if (filters.startedAfter) params.set('started_after', filters.startedAfter);
  if (filters.startedBefore) params.set('started_before', filters.startedBefore);
  if (filters.program) params.set('program', filters.program);
  if (filters.site) params.set('site', filters.site);
  if (filters.scaleL) params.set('scale_l', filters.scaleL);
  if (filters.modelKey) params.set('model', filters.modelKey);
  if (filters.anomalyProfile) params.set('anomaly', filters.anomalyProfile);
  if (filters.tag) params.set('tag', filters.tag);
  if (filters.organism) params.set('organism', filters.organism);
  if (filters.product) params.set('product', filters.product);
  if (filters.campaign) params.set('campaign', filters.campaign);
  if (filters.experimentId) params.set('experiment_id', filters.experimentId);
  if (page > FIRST_PAGE) params.set('page', String(page));
  if (sort) {
    params.set('sort', sort.field);
    params.set('order', sort.order);
  }
  for (const column of serialiseMetricColumns(metricColumns)) {
    params.append(METRIC_COLUMNS_PARAM, column);
  }

  return params.toString();
}

// A `sort` outside the server allowlist 422s, and a 422 replaces the whole list with an
// error card; an unknown value degrades to the default order instead.
function initialSort(searchParams: URLSearchParams): RunSortState {
  const field = RunSortFieldSchema.safeParse(searchParams.get('sort'));
  if (!field.success) return null;
  const order = RunSortOrderSchema.safeParse(searchParams.get('order'));
  return { field: field.data, order: order.success ? order.data : 'asc' };
}

// `?page=abc`, `?page=0` or a float degrades to the first page rather than an offset the
// list cannot show (#538).
function initialPage(searchParams: URLSearchParams): number {
  const value = Number(searchParams.get('page'));
  return Number.isInteger(value) && value >= FIRST_PAGE ? value : FIRST_PAGE;
}

// Sent as `scale_l_min`/`scale_l_max`; the backend 422s on a non-finite bound and a 422
// replaces the whole list with an error card, so a non-numeric value is dropped.
function scaleLParam(searchParams: URLSearchParams): string {
  const value = searchParams.get('scale_l');
  if (!value) return '';
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? value : '';
}

// `experiment_id` is a UUID server-side; a malformed value 422s and the runs view replaces
// the whole list with an error card before the chip that would clear the filter renders.
function experimentIdParam(searchParams: URLSearchParams): string {
  const value = searchParams.get('experiment_id');
  if (!value) return '';
  return UuidSchema.safeParse(value).success ? value : '';
}

// The backend parses these as datetimes and 422s on anything else; a 422 replaces the
// whole list with an error card.
function dateParam(searchParams: URLSearchParams, name: string): string {
  const value = searchParams.get(name);
  if (!value) return '';
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) ? value : '';
}

function initialFilters(searchParams: URLSearchParams): RunsFilterState {
  const validStatuses = Object.values(RunStatus) as string[];
  const requested = new Set(searchParams.getAll('status').filter((v) => validStatuses.includes(v)));
  const status = (Object.values(RunStatus) as RunStatus[]).filter((value) => requested.has(value));
  return {
    status,
    startedAfter: dateParam(searchParams, 'started_after'),
    startedBefore: dateParam(searchParams, 'started_before'),
    searchQuery: searchParams.get('search') || '',
    program: searchParams.get('program') || '',
    site: searchParams.get('site') || '',
    scaleL: scaleLParam(searchParams),
    modelKey: searchParams.get('model') || '',
    anomalyProfile: searchParams.get('anomaly') || '',
    tag: searchParams.get('tag') || '',
    organism: searchParams.get('organism') || '',
    product: searchParams.get('product') || '',
    campaign: searchParams.get('campaign') || '',
    experimentId: experimentIdParam(searchParams),
  };
}

export function useRunsFilters() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const [filters, setFilters] = useState<RunsFilterState>(() => initialFilters(searchParams));
  const [page, setPageState] = useState<number>(() => initialPage(searchParams));
  const [sort, setSortState] = useState<RunSortState>(() => initialSort(searchParams));
  const [metricColumns, setMetricColumnsState] = useState<MetricColumn[]>(() => {
    const fromUrl = parseMetricColumns(searchParams.getAll(METRIC_COLUMNS_PARAM));
    return fromUrl.length > 0 ? fromUrl : readStoredMetricColumns();
  });
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);
  // The query string this hook last wrote or mounted with; any other value on the URL came
  // from outside (palette, pasted link, back/forward) and wins.
  const syncedQueryRef = useRef(searchParams.toString());

  // Filter edits replace: they are debounced and a push per keystroke would fill history.
  // Page moves push so Back walks the pages (#538).
  const writeUrl = useCallback(
    (queryString: string, history: HistoryMode) => {
      syncedQueryRef.current = queryString;
      const url = queryString ? `${pathname}?${queryString}` : pathname;
      if (history === 'push') {
        router.push(url);
      } else {
        router.replace(url);
      }
    },
    [pathname, router]
  );

  const updateUrl = useDebouncedCallback(
    (
      newFilters: RunsFilterState,
      newPage: number,
      newSort: RunSortState,
      newColumns: readonly MetricColumn[]
    ) => writeUrl(filtersToQueryString(newFilters, newPage, newSort, newColumns), 'replace'),
    300
  );

  // /runs is already mounted when the palette pushes /runs?program=…, so the lazy useState
  // initializers never run again; this effect re-seeds state from the URL (#470).
  const queryString = searchParams.toString();
  useEffect(() => {
    if (queryString === syncedQueryRef.current) return;
    // A pending debounced write would rewrite the URL from pre-navigation state.
    updateUrl.cancel();
    syncedQueryRef.current = queryString;
    const params = new URLSearchParams(queryString);
    setFilters(initialFilters(params));
    setPageState(initialPage(params));
    setSortState(initialSort(params));
    // A URL that names no columns must not drop the stored set.
    const urlColumns = parseMetricColumns(params.getAll(METRIC_COLUMNS_PARAM));
    setMetricColumnsState(urlColumns.length > 0 ? urlColumns : readStoredMetricColumns());
  }, [queryString, updateUrl]);

  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) => {
      const newFilters = { ...filters, ...partialFilters };
      setFilters(newFilters);
      setPageState(FIRST_PAGE);
      updateUrl(newFilters, FIRST_PAGE, sort, metricColumns);
    },
    [filters, metricColumns, sort, updateUrl]
  );

  // Ref so `setPage` keeps a stable identity: the runs view's load effect depends on it and
  // would refetch on every render otherwise.
  const latest = useRef({ filters, sort, writeUrl, metricColumns });
  useEffect(() => {
    latest.current = { filters, sort, writeUrl, metricColumns };
  });

  // Cancel the pending filter write first: it closes over the old page and would put the
  // URL back on it.
  const movePage = useCallback(
    (nextPage: number, history: HistoryMode) => {
      setPageState(nextPage);
      updateUrl.cancel();
      latest.current.writeUrl(
        filtersToQueryString(
          latest.current.filters,
          nextPage,
          latest.current.sort,
          latest.current.metricColumns
        ),
        history
      );
    },
    [updateUrl]
  );

  const setPage = useCallback((nextPage: number) => movePage(nextPage, 'push'), [movePage]);

  // Replace, not push: pushing a correction of an unusable URL traps Back on this page.
  const correctPage = useCallback((nextPage: number) => movePage(nextPage, 'replace'), [movePage]);

  const setSort = useCallback(
    (nextSort: RunSortState) => {
      setSortState(nextSort);
      setPageState(FIRST_PAGE);
      updateUrl.cancel();
      latest.current.writeUrl(
        filtersToQueryString(
          latest.current.filters,
          FIRST_PAGE,
          nextSort,
          latest.current.metricColumns
        ),
        'push'
      );
    },
    [updateUrl]
  );

  const setMetricColumns = useCallback(
    (next: readonly MetricColumn[]) => {
      const columns = [...next];
      setMetricColumnsState(columns);
      storeMetricColumns(columns);
      updateUrl.cancel();
      latest.current.writeUrl(
        filtersToQueryString(latest.current.filters, page, latest.current.sort, columns),
        'replace'
      );
    },
    [page, updateUrl]
  );

  const clearFilters = useCallback(() => {
    const clearedFilters = EMPTY_RUN_FILTERS;
    setFilters(clearedFilters);
    setPageState(FIRST_PAGE);
    // Sort and columns survive a clear: neither is a filter.
    updateUrl.cancel();
    writeUrl(filtersToQueryString(clearedFilters, FIRST_PAGE, sort, metricColumns), 'replace');
  }, [metricColumns, sort, updateUrl, writeUrl]);

  const hasActiveFilters = useMemo(() => computeHasActiveFilters(filters), [filters]);

  return {
    filters,
    metricColumns,
    setMetricColumns,
    page,
    setPage,
    correctPage,
    sort,
    setSort,
    debouncedSearch,
    updateFilters,
    clearFilters,
    hasActiveFilters,
  };
}
