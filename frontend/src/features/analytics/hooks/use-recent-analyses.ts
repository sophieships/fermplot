'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`${principal.id}:${active_workspace.id}`) for the same reason
// the dashboard ones do: a workspace switch must not serve the previous workspace's rows.

/** Analysis runs the table lists. */
export const RECENT_ANALYSES_LIMIT = 20;

// 200 is the page-size ceiling /runs declares. An analysis whose run is not among the 200
// newest runs falls back to the raw run id as its link label.
/** Runs sampled to turn an analysis run's `run_id` into a run name. */
export const RUN_NAME_SAMPLE_CAP = 200;

/**
 * The newest analysis runs plus the names of the runs they belong to.
 *
 * `isPending` rather than `isLoading`: a query with no cached data that react-query has
 * paused (offline) reports `isLoading` false, and the table would claim the workspace has
 * no analyses.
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

  // Memoized so the map's identity is as stable as the data it indexes; a fresh Map every
  // render would loop any consumer that memoizes on it.
  const runNames = useMemo(
    () => new Map((runs.data?.runs ?? []).map((run) => [run.id, run.name])),
    [runs.data]
  );

  return {
    analyses: analyses.data?.analysis_runs ?? [],
    // Names only label a link the row already has, so a failed run list degrades to the raw
    // id instead of failing the table that did load...
    runNames,
    isLoading: analyses.isPending,
    isError: analyses.isError,
    error: analyses.error,
    // ...but the degradation is reported: without this, a rejected /runs page (a 5xx, or a
    // schema break that /runs itself would shout about) shows a table of bare ids with no
    // hint that anything failed. Only rejections; a run list still in flight or paused
    // offline resolves itself, and the ids it shows meanwhile are correct and still link.
    runNamesError: runs.isError ? runs.error : null,
    refetch: () => {
      void Promise.all([analyses.refetch(), runs.refetch()]);
    },
  };
}
