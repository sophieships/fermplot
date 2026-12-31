import { getRouteApi } from '@tanstack/react-router';
import { useCallback, useMemo } from 'react';
import { useDebounce } from 'use-debounce';
import { FIRST_PAGE, pageFromQuery, useUrlQueryState } from '@/hooks/use-url-query-state';
import {
  type MetricColumn,
  parseMetricColumns,
  readStoredMetricColumns,
  serialiseMetricColumns,
  storeMetricColumns,
} from '@/lib/metric-columns';
import { RunStatus } from '@/lib/run-status';
import type { RunsFilterState } from '@/lib/run-types';
import { EMPTY_RUN_FILTERS } from '@/lib/run-types';
import { UuidSchema } from '@/lib/validation/common.schema';
import {
  type RunSortField,
  RunSortFieldSchema,
  type RunSortOrder,
  RunSortOrderSchema,
} from '@/lib/validation/runs.schema';
import type { RunsSearch } from '@/lib/validation/search.schema';
import { hasActiveFilters as computeHasActiveFilters } from '../lib/run-filters';

const runsRoute = getRouteApi('/_dashboard/runs');

export type RunSortState = { field: RunSortField; order: RunSortOrder } | null;

interface RunsQueryState {
  filters: RunsFilterState;
  page: number;
  sort: RunSortState;
  metricColumns: MetricColumn[];
}

function toQuery({ filters, page, sort, metricColumns }: RunsQueryState): RunsSearch {
  return {
    status: [...filters.status, ...filters.undeclaredStatus],
    strain: filters.strain,
    medium: filters.medium,
    strain_medium_match:
      filters.strain.length && filters.medium.length && filters.strainMediumMatch === 'or'
        ? 'or'
        : undefined,
    search: filters.searchQuery || undefined,
    started_after: filters.startedAfter || undefined,
    started_before: filters.startedBefore || undefined,
    program: filters.program || undefined,
    site: filters.site || undefined,
    scale_l: filters.scaleL || undefined,
    model: filters.modelKey || undefined,
    tag: filters.tag || undefined,
    organism: filters.organism || undefined,
    product: filters.product || undefined,
    campaign: filters.campaign || undefined,
    seed_source: filters.seedSource || undefined,
    experiment_id: filters.experimentId || undefined,
    flagged: filters.flagged ? 'true' : undefined,
    page: page > FIRST_PAGE ? String(page) : undefined,
    sort: sort?.field,
    order: sort?.order,
    column: serialiseMetricColumns(metricColumns),
  };
}

// A `sort` outside the server allowlist 422s, and a 422 replaces the whole list with an
// error card; an unknown value degrades to the default order instead.
function initialSort(search: RunsSearch): RunSortState {
  const field = RunSortFieldSchema.safeParse(search.sort);
  if (!field.success) return null;
  const order = RunSortOrderSchema.safeParse(search.order);
  return { field: field.data, order: order.success ? order.data : 'asc' };
}

// Sent as `scale_l_min`/`scale_l_max`; the backend 422s on a non-finite bound and a 422
// replaces the whole list with an error card, so a non-numeric value is dropped.
function scaleLParam(value: string | undefined): string {
  if (!value) return '';
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? value : '';
}

// `experiment_id` is a UUID server-side; a malformed value 422s and the runs view replaces
// the whole list with an error card before the chip that would clear the filter renders.
function experimentIdParam(value: string | undefined): string {
  if (!value) return '';
  return UuidSchema.safeParse(value).success ? value : '';
}

// The backend parses these as datetimes and 422s on anything else; a 422 replaces the
// whole list with an error card.
function dateParam(value: string | undefined): string {
  if (!value) return '';
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) ? value : '';
}

function initialFilters(search: RunsSearch): RunsFilterState {
  const declared: readonly string[] = Object.values(RunStatus);
  const requested = new Set(search.status?.filter(Boolean));
  const status = Object.values(RunStatus).filter((value) => requested.has(value));
  return {
    status,
    strain: [...new Set(search.strain?.filter(Boolean))],
    medium: [...new Set(search.medium?.filter(Boolean))],
    strainMediumMatch: search.strain_medium_match === 'or' ? 'or' : 'and',
    undeclaredStatus: [...requested].filter((value) => !declared.includes(value)),
    startedAfter: dateParam(search.started_after),
    startedBefore: dateParam(search.started_before),
    searchQuery: search.search || '',
    program: search.program || '',
    site: search.site || '',
    scaleL: scaleLParam(search.scale_l),
    modelKey: search.model || '',
    tag: search.tag || '',
    organism: search.organism || '',
    product: search.product || '',
    campaign: search.campaign || '',
    seedSource: search.seed_source || '',
    experimentId: experimentIdParam(search.experiment_id),
    flagged: search.flagged === 'true',
  };
}

function fromQuery(search: RunsSearch): RunsQueryState {
  const urlColumns = parseMetricColumns(search.column ?? []);
  return {
    filters: initialFilters(search),
    page: pageFromQuery(search.page),
    sort: initialSort(search),
    // A URL that names no columns must not drop the stored set.
    metricColumns: urlColumns.length > 0 ? urlColumns : readStoredMetricColumns(),
  };
}

export function useRunsFilters() {
  // Filter edits replace after a pause: a push per keystroke would fill history.
  const { state, commit, commitDebounced, setPage, correctPage } = useUrlQueryState(
    runsRoute.useSearch(),
    fromQuery,
    toQuery,
    300
  );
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
