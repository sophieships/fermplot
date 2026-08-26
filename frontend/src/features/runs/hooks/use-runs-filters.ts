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

/** The first page, which the URL leaves unsaid. */
const FIRST_PAGE = 1;

/** Whether a URL write becomes a history entry of its own, or overwrites the current one. */
type HistoryMode = 'push' | 'replace';

/**
 * The order the list is in, or `null` for the server's default (newest first).
 *
 * `null` rather than a `created_at desc` literal so the default stays the server's to
 * define and never appears in the URL -- a shared link says only what was chosen.
 */
export type RunSortState = { field: RunSortField; order: RunSortOrder } | null;

/** The query string `filters` would produce; the URL keeps only non-default values. */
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
  // Repeated, so a link carries the reader's columns in the order they added them.
  for (const column of serialiseMetricColumns(metricColumns)) {
    params.append(METRIC_COLUMNS_PARAM, column);
  }

  return params.toString();
}

/**
 * The ordering the URL asks for, or none when it does not name a valid one.
 *
 * Both halves have to be recognised: the server 422s on a field outside its allowlist
 * (`backend/app/schemas/runs.py`, `RunSortField`), and a 422 here replaces the whole list
 * with an error card -- the same trap `experiment_id` fell into. A hand-edited or stale
 * value degrades to the default order, which is always readable.
 */
function initialSort(searchParams: URLSearchParams): RunSortState {
  const field = RunSortFieldSchema.safeParse(searchParams.get('sort'));
  if (!field.success) return null;
  const order = RunSortOrderSchema.safeParse(searchParams.get('order'));
  return { field: field.data, order: order.success ? order.data : 'asc' };
}

/**
 * The 1-based page the URL asks for, which is what makes a page shareable and reachable
 * with the back button (#538). Anything that is not a whole page number -- a hand-edited
 * `?page=abc`, `?page=0`, a float -- degrades to the first page rather than to an offset
 * the list cannot show.
 */
function initialPage(searchParams: URLSearchParams): number {
  const value = Number(searchParams.get('page'));
  return Number.isInteger(value) && value >= FIRST_PAGE ? value : FIRST_PAGE;
}

/**
 * The scale the URL asks to filter by, as the raw string the select round-trips.
 *
 * Sent as `scale_l_min`/`scale_l_max` bounds, which the backend rejects with 422 unless
 * they are finite numbers (`runs.py`, "scale_l bounds must be finite"). A hand-edited
 * `?scale_l=big` would take the whole list down with it, so a non-numeric value is
 * dropped the way a malformed `experiment_id` is.
 */
function scaleLParam(searchParams: URLSearchParams): string {
  const value = searchParams.get('scale_l');
  if (!value) return '';
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? value : '';
}

/**
 * The experiment id the URL asks to filter by, or none when it is not an id.
 *
 * Every other filter here is a free-form string the backend accepts, but `experiment_id` is
 * declared a UUID server-side (`runs.py`), so a hand-edited or truncated value returns 422
 * and the runs view replaces the whole list with an error card — before the chip that would
 * clear the filter is rendered, leaving no way out but editing the URL. Dropping the value
 * degrades to an unfiltered list, which is recoverable; `status` already falls back the
 * same way.
 */
function experimentIdParam(searchParams: URLSearchParams): string {
  const value = searchParams.get('experiment_id');
  if (!value) return '';
  return UuidSchema.safeParse(value).success ? value : '';
}

/**
 * An ISO calendar date the URL asks to bound the list by, or none.
 *
 * The backend parses these as datetimes and 422s on anything else, and a 422 replaces the
 * whole list with an error card -- the same trap `experiment_id` fell into. A hand-edited
 * `?started_after=last%20tuesday` degrades to an unbounded list, which is recoverable.
 */
function dateParam(searchParams: URLSearchParams, name: string): string {
  const value = searchParams.get(name);
  if (!value) return '';
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) ? value : '';
}

function initialFilters(searchParams: URLSearchParams): RunsFilterState {
  const validStatuses = Object.values(RunStatus) as string[];
  // Repeated `?status=` values, de-duplicated in the enum's own order so two URLs naming
  // the same set produce the same chip and the same request.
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
  // The URL wins over the stored set: a shared link that names columns is a request to
  // see those columns, not to see whatever this browser last chose.
  const [metricColumns, setMetricColumnsState] = useState<MetricColumn[]>(() => {
    const fromUrl = parseMetricColumns(searchParams.getAll(METRIC_COLUMNS_PARAM));
    return fromUrl.length > 0 ? fromUrl : readStoredMetricColumns();
  });
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);
  // The query string the filter state currently reflects: what this hook last wrote, or
  // what it was mounted with. Anything else arriving on the URL came from outside — a
  // command-palette filter jump, a pasted link, back/forward — and wins.
  const syncedQueryRef = useRef(searchParams.toString());

  /**
   * Write a query string to the URL, either as a new history entry or over the current one.
   *
   * Filter edits replace: they are debounced, and a typed search term would otherwise
   * leave one history entry per keystroke for the back button to grind through. Deliberate
   * page moves push, so back/forward walk the pages the way they walk any other navigation
   * (#538) -- `?page=` alone made a page linkable but left Back leaving the list entirely.
   */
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

  // Without this the state seeded at mount would outlive the URL: /runs is already
  // mounted when the palette pushes /runs?program=…, so React re-renders the same
  // component and the lazy `useState` initializer never runs again (#470).
  const queryString = searchParams.toString();
  useEffect(() => {
    if (queryString === syncedQueryRef.current) return;
    // A URL from outside supersedes any write still waiting out its debounce; letting
    // that write land would rewrite the URL from pre-navigation state and strand the
    // filter bar showing something the URL no longer says.
    updateUrl.cancel();
    syncedQueryRef.current = queryString;
    const params = new URLSearchParams(queryString);
    setFilters(initialFilters(params));
    setPageState(initialPage(params));
    setSortState(initialSort(params));
    // Same rule as at mount: a URL that names columns is a request to see those, and one
    // that names none has no opinion -- a palette jump to `/runs?program=…` must not
    // silently drop the columns this browser chose and still remembers.
    const urlColumns = parseMetricColumns(params.getAll(METRIC_COLUMNS_PARAM));
    setMetricColumnsState(urlColumns.length > 0 ? urlColumns : readStoredMetricColumns());
  }, [queryString, updateUrl]);

  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) => {
      const newFilters = { ...filters, ...partialFilters };
      setFilters(newFilters);
      // Page 7 of the old filter is not page 7 of the new one -- usually it does not exist
      // at all -- so a filter change starts the result set over.
      setPageState(FIRST_PAGE);
      updateUrl(newFilters, FIRST_PAGE, sort, metricColumns);
    },
    [filters, metricColumns, sort, updateUrl]
  );

  // What `setPage` needs to write a URL, kept in a ref so the callback itself never
  // changes identity. The runs view reloads its list from an effect that depends on
  // `setPage`; a `setPage` rebuilt whenever `filters` or the router object changed would
  // make that effect refetch on every render.
  const latest = useRef({ filters, sort, writeUrl, metricColumns });
  useEffect(() => {
    latest.current = { filters, sort, writeUrl, metricColumns };
  });

  /**
   * Move to a 1-based page, writing it to the URL at once.
   *
   * Not debounced, unlike a filter edit: paging is a single deliberate click with nothing
   * to coalesce, and the pending filter write is cancelled first because it closes over
   * the same filters this one carries -- letting it land afterwards would put the URL back
   * on the page just left.
   */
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

  /** A page the reader asked for. Pushes, so Back returns to the page they came from. */
  const setPage = useCallback((nextPage: number) => movePage(nextPage, 'push'), [movePage]);

  /**
   * A page nobody asked for: the list correcting a `?page=` past the end of the result set.
   *
   * Replaces rather than pushes. The URL being corrected is one the reader cannot use, so
   * pushing would build a history entry whose only effect is to bounce them straight back
   * here on Back -- the correction re-runs, and Back is trapped.
   */
  const correctPage = useCallback((nextPage: number) => movePage(nextPage, 'replace'), [movePage]);

  /**
   * Order the whole result set by one column, or return to the server's default.
   *
   * Written immediately and pushed, unlike a filter edit: a header click is one deliberate
   * act with nothing to coalesce, and Back should undo it. The page resets because page 7
   * of one order is not page 7 of another.
   */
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

  /**
   * Replace the metric column set, in the URL and in this browser's memory.
   *
   * Both, and in that order of precedence on read: the URL makes a column set shareable,
   * and localStorage makes it the reader's default on a link that names none.
   */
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
    // The order survives: it is not a filter, and clearing the filters is a request to see
    // everything, not a request to see it in a different order.
    updateUrl.cancel();
    // The columns survive: a metric column is not a filter, and clearing the filters is
    // a request to see everything, not to see less about it.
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
