'use client';

import { useNavigate, useRouter } from '@tanstack/react-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';

export const FIRST_PAGE = 1;

export type HistoryMode = 'push' | 'replace';

// `?page=abc`, `?page=0` or a float degrades to the first page rather than an offset the
// list cannot show (#538).
export function pageFromQuery(page: string | undefined): number {
  const value = Number(page);
  return Number.isInteger(value) && value >= FIRST_PAGE ? value : FIRST_PAGE;
}

export interface UrlQueryState<S> {
  state: S;
  commit: (update: (current: S) => S, history: HistoryMode) => void;
  commitDebounced: (update: (current: S) => S) => void;
  setPage: (page: number) => void;
  correctPage: (page: number) => void;
}

export function useUrlQueryState<
  S extends { page: number },
  Q extends Record<string, string | string[] | undefined>,
>(
  search: Q,
  fromQuery: (search: Q) => S,
  toQuery: (state: S) => Q,
  debounceMs: number
): UrlQueryState<S> {
  const router = useRouter();
  const navigate = useNavigate();
  const searchStr = router.options.stringifySearch(search);

  const [state, setState] = useState<S>(() => fromQuery(search));
  // The query string this hook last wrote or mounted with; any other value on the URL came
  // from outside (palette, pasted link, back/forward) and wins.
  const syncedQueryRef = useRef(searchStr);

  const writeUrl = useCallback(
    (query: Q, history: HistoryMode) => {
      syncedQueryRef.current = router.options.stringifySearch(query);
      void navigate({ to: '.', search: query, replace: history === 'replace' });
    },
    [navigate, router]
  );

  // Everything a commit needs is read through this ref so `commit` keeps a stable identity:
  // the runs view's load effect depends on the callbacks built from it and would refetch on
  // every render otherwise.
  const latest = useRef({ state, fromQuery, toQuery, writeUrl });
  useEffect(() => {
    latest.current = { state, fromQuery, toQuery, writeUrl };
  });

  const writeDebounced = useDebouncedCallback(
    (next: S) => latest.current.writeUrl(latest.current.toQuery(next), 'replace'),
    debounceMs
  );

  const advance = useCallback((update: (current: S) => S): S => {
    const next = update(latest.current.state);
    latest.current = { ...latest.current, state: next };
    setState(next);
    return next;
  }, []);

  const commit = useCallback(
    (update: (current: S) => S, history: HistoryMode) => {
      const next = advance(update);
      // A pending debounced write closes over the state before this one and would undo it.
      writeDebounced.cancel();
      latest.current.writeUrl(latest.current.toQuery(next), history);
    },
    [advance, writeDebounced]
  );

  const commitDebounced = useCallback(
    (update: (current: S) => S) => writeDebounced(advance(update)),
    [advance, writeDebounced]
  );

  // Page moves push so Back walks the pages (#538).
  const setPage = useCallback(
    (page: number) => commit((current) => ({ ...current, page }), 'push'),
    [commit]
  );

  // Replace, not push: pushing a correction of an unusable URL traps Back on this page.
  const correctPage = useCallback(
    (page: number) => commit((current) => ({ ...current, page }), 'replace'),
    [commit]
  );

  // /runs is already mounted when the palette pushes /runs?program=…, so the lazy useState
  // initializer never runs again; this effect re-seeds the state from the URL (#470).
  useEffect(() => {
    if (searchStr === syncedQueryRef.current) return;
    // A pending debounced write would rewrite the URL from pre-navigation state.
    writeDebounced.cancel();
    syncedQueryRef.current = searchStr;
    const seeded = latest.current.fromQuery(search);
    latest.current = { ...latest.current, state: seeded };
    setState(seeded);
  }, [search, searchStr, writeDebounced]);

  return { state, commit, commitDebounced, setPage, correctPage };
}
