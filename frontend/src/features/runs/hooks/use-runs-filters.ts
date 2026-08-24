'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDebounce, useDebouncedCallback } from 'use-debounce';
import { UuidSchema } from '@/lib/validation/common.schema';
import type { RunsFilterState } from '../types';
import { RunStatus } from '../types';

/** The first page, which the URL leaves unsaid. */
const FIRST_PAGE = 1;

/** The query string `filters` would produce; the URL keeps only non-default values. */
function filtersToQueryString(filters: RunsFilterState, page: number): string {
  const params = new URLSearchParams();

  if (filters.status !== 'all') params.set('status', filters.status);
  if (filters.searchQuery) params.set('search', filters.searchQuery);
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

  return params.toString();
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
  const [debouncedSearch] = useDebounce(filters.searchQuery, 300);
  // The query string the filter state currently reflects: what this hook last wrote, or
  // what it was mounted with. Anything else arriving on the URL came from outside — a
  // command-palette filter jump, a pasted link, back/forward — and wins.
  const syncedQueryRef = useRef(searchParams.toString());

  const writeUrl = useCallback(
    (queryString: string) => {
      syncedQueryRef.current = queryString;
      router.replace(queryString ? `${pathname}?${queryString}` : pathname);
    },
    [pathname, router]
  );

  const updateUrl = useDebouncedCallback(
    (newFilters: RunsFilterState, newPage: number) =>
      writeUrl(filtersToQueryString(newFilters, newPage)),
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
  }, [queryString, updateUrl]);

  const updateFilters = useCallback(
    (partialFilters: Partial<RunsFilterState>) => {
      const newFilters = { ...filters, ...partialFilters };
      setFilters(newFilters);
      // Page 7 of the old filter is not page 7 of the new one -- usually it does not exist
      // at all -- so a filter change starts the result set over.
      setPageState(FIRST_PAGE);
      updateUrl(newFilters, FIRST_PAGE);
    },
    [filters, updateUrl]
  );

  // What `setPage` needs to write a URL, kept in a ref so the callback itself never
  // changes identity. The runs view reloads its list from an effect that depends on
  // `setPage`; a `setPage` rebuilt whenever `filters` or the router object changed would
  // make that effect refetch on every render.
  const latest = useRef({ filters, writeUrl });
  useEffect(() => {
    latest.current = { filters, writeUrl };
  });

  /**
   * Move to a 1-based page, writing it to the URL at once.
   *
   * Not debounced, unlike a filter edit: paging is a single deliberate click with nothing
   * to coalesce, and the pending filter write is cancelled first because it closes over
   * the same filters this one carries -- letting it land afterwards would put the URL back
   * on the page just left.
   */
  const setPage = useCallback(
    (nextPage: number) => {
      setPageState(nextPage);
      updateUrl.cancel();
      latest.current.writeUrl(filtersToQueryString(latest.current.filters, nextPage));
    },
    [updateUrl]
  );

  const clearFilters = useCallback(() => {
    const clearedFilters: RunsFilterState = {
      status: 'all',
      searchQuery: '',
      program: '',
      site: '',
      scaleL: '',
      modelKey: '',
      anomalyProfile: '',
      tag: '',
      organism: '',
      product: '',
      campaign: '',
      experimentId: '',
    };
    setFilters(clearedFilters);
    setPageState(FIRST_PAGE);
    updateUrl.cancel();
    writeUrl('');
  }, [updateUrl, writeUrl]);

  const hasActiveFilters = useMemo(
    () =>
      filters.status !== 'all' ||
      filters.searchQuery.length > 0 ||
      filters.program.length > 0 ||
      filters.site.length > 0 ||
      Boolean(filters.scaleL) ||
      filters.modelKey.length > 0 ||
      filters.anomalyProfile.length > 0 ||
      filters.tag.length > 0 ||
      Boolean(filters.organism) ||
      Boolean(filters.product) ||
      Boolean(filters.campaign) ||
      Boolean(filters.experimentId),
    [filters]
  );

  return {
    filters,
    page,
    setPage,
    debouncedSearch,
    updateFilters,
    clearFilters,
    hasActiveFilters,
  };
}
