'use client';

import { useNavigate } from '@tanstack/react-router';
import { useCallback } from 'react';
import type { HistoryMode } from '@/hooks/use-url-query-state';

export type QueryChanges = Record<string, string | null>;

/** Merges `changes` into the current page's search; a `null` removes its key. */
export function useQueryWriter(): (changes: QueryChanges, history?: HistoryMode) => void {
  const navigate = useNavigate();

  return useCallback(
    (changes: QueryChanges, history: HistoryMode = 'replace') => {
      const merged = Object.entries(changes).map(([key, value]) => [key, value ?? undefined]);
      void navigate({
        to: '.',
        search: (current: Record<string, unknown>) => ({
          ...current,
          ...Object.fromEntries(merged),
        }),
        replace: history === 'replace',
      });
    },
    [navigate]
  );
}
