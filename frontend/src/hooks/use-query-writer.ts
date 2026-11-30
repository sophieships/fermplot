'use client';

import { useCallback } from 'react';
import type { HistoryMode } from '@/hooks/use-url-query-state';
import { useRouter, useSearchParams } from '@/lib/navigation';

export type QueryChanges = Record<string, string | null>;

export function useQueryWriter(
  basePath: string
): (changes: QueryChanges, history?: HistoryMode) => void {
  const router = useRouter();
  const searchParams = useSearchParams();

  return useCallback(
    (changes: QueryChanges, history: HistoryMode = 'replace') => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      const url = query ? `${basePath}?${query}` : basePath;
      if (history === 'push') router.push(url);
      else router.replace(url);
    },
    [basePath, router, searchParams]
  );
}
