'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey so a workspace switch cannot serve the previous workspace's rows.

export const RECENT_ANALYSES_LIMIT = 20;

// 200 is the page-size ceiling `/runs` declares.
export const RUN_NAME_SAMPLE_CAP = 200;

/**
 * Newest analysis runs with their run names. `isPending`, not `isLoading`: a paused
 * (offline) query reports `isLoading` false and the table would claim no analyses.
 */
export function useRecentAnalyses() {
  const { scopeKey } = useCurrentUser();

  const analyses = useQuery({
    queryKey: ['analytics', scopeKey, 'analysis-runs', { limit: RECENT_ANALYSES_LIMIT }],
    queryFn: () => analysisAPI.list({ limit: RECENT_ANALYSES_LIMIT }),
  });
  const runs = useQuery({
    queryKey: ['analytics', scopeKey, 'runs', { limit: RUN_NAME_SAMPLE_CAP }],
    queryFn: () => runsAPI.list({ limit: RUN_NAME_SAMPLE_CAP }),
  });

  // Memoized: a fresh Map every render would loop any consumer that memoizes on it.
  const runNames = useMemo(
    () => new Map((runs.data?.runs ?? []).map((run) => [run.id, run.name])),
    [runs.data]
  );

  return {
    analyses: analyses.data?.analysis_runs ?? [],
    runNames,
    isLoading: analyses.isPending,
    isError: analyses.isError,
    error: analyses.error,
    // Only rejections are reported: a failed /runs page otherwise shows bare ids with no hint.
    // An in-flight or paused list resolves itself and its ids still link.
    runNamesError: runs.isError ? runs.error : null,
    refetch: () => {
      void Promise.all([analyses.refetch(), runs.refetch()]);
    },
  };
}
