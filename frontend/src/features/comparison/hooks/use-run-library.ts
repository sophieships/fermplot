'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useDebounce } from 'use-debounce';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunSummary } from '@/lib/validation/runs.schema';

export const RUN_LIBRARY_PAGE_SIZE = 50;

export interface RunLibrary {
  runs: RunSummary[];
  cache: ReadonlyMap<string, RunSummary>;
  total: number;
  offset: number;
  setOffset: (offset: number) => void;
  search: string;
  setSearch: (search: string) => void;
  settledSearch: string;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

export function useRunLibrary(
  filters: RunsListParams = {},
  { enabled = true }: { enabled?: boolean } = {}
): RunLibrary {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [cache, setCache] = useState<Map<string, RunSummary>>(new Map());
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search, 300);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  // Serialised so an object literal rebuilt on every render does not re-arm the request.
  const filterKey = JSON.stringify(filters);

  const load = useCallback(async () => {
    controllerRef.current?.abort();
    if (!enabled) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    setError(null);
    setLoading(true);
    try {
      const response = await runsAPI.list(
        {
          ...(JSON.parse(filterKey) as RunsListParams),
          limit: RUN_LIBRARY_PAGE_SIZE,
          offset,
          ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
        },
        { signal: controller.signal }
      );
      if (controller.signal.aborted) return;
      // A filter that shrank the result set can leave the reader on a page past its end.
      if (response.total > 0 && offset >= response.total) {
        setOffset(Math.floor((response.total - 1) / RUN_LIBRARY_PAGE_SIZE) * RUN_LIBRARY_PAGE_SIZE);
        return;
      }
      setRuns(response.runs ?? []);
      setTotal(response.total);
      setCache((previous) => {
        const next = new Map(previous);
        for (const run of response.runs) next.set(String(run.id), run);
        return next;
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'useRunLibrary.load' });
      setError(err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [debouncedSearch, offset, filterKey, enabled]);

  useEffect(() => {
    void load();
    return () => controllerRef.current?.abort();
  }, [load]);

  const reload = useCallback(() => void load(), [load]);

  const setSearchAndReset = useCallback((next: string) => {
    setSearch(next);
    setOffset(0);
  }, []);

  return {
    runs,
    cache,
    total,
    offset,
    setOffset,
    search,
    setSearch: setSearchAndReset,
    settledSearch: debouncedSearch.trim(),
    loading,
    error,
    reload,
  };
}
