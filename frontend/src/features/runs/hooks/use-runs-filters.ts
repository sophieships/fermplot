'use client';

import { useCallback, useMemo } from 'react';
import { useDebounce } from 'use-debounce';
import { FIRST_PAGE, pageFromQuery, useUrlQueryState } from '@/hooks/use-url-query-state';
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

export type RunSortState = { field: RunSortField; order: RunSortOrder } | null;

interface RunsQueryState {
  filters: RunsFilterState;
  page: number;
  sort: RunSortState;
  metricColumns: MetricColumn[];
}

function toQueryString({ filters, page, sort, metricColumns }: RunsQueryState): string {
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

function fromQuery(searchParams: URLSearchParams): RunsQueryState {
  const urlColumns = parseMetricColumns(searchParams.getAll(METRIC_COLUMNS_PARAM));
  return {
    filters: initialFilters(searchParams),
    page: pageFromQuery(searchParams),
    sort: initialSort(searchParams),
    // A URL that names no columns must not drop the stored set.
    metricColumns: urlColumns.length > 0 ? urlColumns : readStoredMetricColumns(),
  };
}

export function useRunsFilters() {
  // Filter edits replace after a pause: a push per keystroke would fill history.
  const { state, commit, commitDebounced } = useUrlQueryState(fromQuery, toQueryString, 300);
  const { filters, page, sort, metricColumns } = state;
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);

  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) =>
      commitDebounced((current) => ({
        ...current,
        filters: { ...current.filters, ...partialFilters },
        page: FIRST_PAGE,
      })),
    [commitDebounced]
  );

  // Page moves push so Back walks the pages (#538).
  const setPage = useCallback(
    (nextPage: number) => commit((current) => ({ ...current, page: nextPage }), 'push'),
    [commit]
  );

  // Replace, not push: pushing a correction of an unusable URL traps Back on this page.
  const correctPage = useCallback(
    (nextPage: number) => commit((current) => ({ ...current, page: nextPage }), 'replace'),
    [commit]
  );

  const setSort = useCallback(
    (nextSort: RunSortState) =>
      commit((current) => ({ ...current, sort: nextSort, page: FIRST_PAGE }), 'push'),
    [commit]
  );

  const setMetricColumns = useCallback(
    (next: readonly MetricColumn[]) => {
      const columns = [...next];
      storeMetricColumns(columns);
      commit((current) => ({ ...current, metricColumns: columns }), 'replace');
    },
    [commit]
  );

  // Sort and columns survive a clear: neither is a filter.
  const clearFilters = useCallback(
    () =>
      commit(
        (current) => ({ ...current, filters: EMPTY_RUN_FILTERS, page: FIRST_PAGE }),
        'replace'
      ),
    [commit]
  );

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
