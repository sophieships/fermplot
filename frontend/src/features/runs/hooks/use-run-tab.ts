'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback } from 'react';
import { DEFAULT_RUN_TAB, parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import { useQueryWriter } from '@/hooks/use-query-writer';

export interface UseRunTabResult {
  activeTab: RunTab;
  selectTab: (tab: RunTab) => void;
}

// `replace`, not `push`: switching tabs is not a step Back should walk through.
export function useRunTab(runId: string): UseRunTabResult {
  const searchParams = useSearchParams();
  const write = useQueryWriter(`/runs/${runId}`);
  const activeTab = parseRunTab(searchParams.get('tab'));

  const selectTab = useCallback(
    (value: RunTab) => write({ tab: value === DEFAULT_RUN_TAB ? null : value }),
    [write]
  );

  return { activeTab, selectTab };
}
