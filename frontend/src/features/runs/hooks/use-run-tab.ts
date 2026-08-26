'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback } from 'react';
import { DEFAULT_RUN_TAB, parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';

export interface UseRunTabResult {
  activeTab: RunTab;
  selectTab: (tab: RunTab) => void;
}

/**
 * The open tab, addressed by `?tab=`.
 *
 * `replace`, not `push`: switching tabs is not a step the back button should have to walk
 * through. Every other run-detail parameter — the plotted metrics, the x-axis mode —
 * survives the rewrite, so a link to one tab keeps the reader's view of it.
 */
export function useRunTab(runId: string): UseRunTabResult {
  const router = useRouter();
  const searchParams = useSearchParams();
  const activeTab = parseRunTab(searchParams.get('tab'));

  const selectTab = useCallback(
    (value: RunTab) => {
      const next = new URLSearchParams(searchParams.toString());
      if (value === DEFAULT_RUN_TAB) {
        next.delete('tab');
      } else {
        next.set('tab', value);
      }
      const query = next.toString();
      router.replace(query ? `/runs/${runId}?${query}` : `/runs/${runId}`);
    },
    [router, runId, searchParams]
  );

  return { activeTab, selectTab };
}
