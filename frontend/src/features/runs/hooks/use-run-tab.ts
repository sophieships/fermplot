'use client';

import { getRouteApi } from '@tanstack/react-router';
import { useCallback, useState } from 'react';
import { parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import { useQueryWriter } from '@/hooks/use-query-writer';

const runRoute = getRouteApi('/_dashboard/runs/$id');

export interface UseRunTabResult {
  activeTab: RunTab;
  selectTab: (tab: RunTab) => void;
}

// The landing tab is fixed by the first run read: an upload finishing while the page is
// open must not move the reader from Overview to Data.
// `replace`, not `push`: switching tabs is not a step Back should walk through.
export function useRunTab(runId: string, landingTab: RunTab | null): UseRunTabResult {
  const tab = runRoute.useSearch({ select: (search) => search.tab });
  const write = useQueryWriter();
  const [landing, setLanding] = useState<{ runId: string; tab: RunTab } | null>(null);
  if (landingTab !== null && landing?.runId !== runId) {
    setLanding({ runId, tab: landingTab });
  }
  const defaultTab = (landing?.runId === runId ? landing.tab : landingTab) ?? 'overview';
  const activeTab = parseRunTab(tab ?? null) ?? defaultTab;

  const selectTab = useCallback(
    (value: RunTab) => write({ tab: value === defaultTab ? null : value }),
    [write, defaultTab]
  );

  return { activeTab, selectTab };
}
