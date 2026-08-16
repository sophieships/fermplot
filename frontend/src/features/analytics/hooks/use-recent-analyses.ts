'use client';

import { useQuery } from '@tanstack/react-query';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`${principal.id}:${active_workspace.id}`) for the same reason
// the dashboard ones do: a workspace switch must not serve the previous workspace's rows.

/** Analysis runs the table lists. */
export const RECENT_ANALYSES_LIMIT = 20;

// 200 is the page-size ceiling /runs declares. Analyses older than the newest 200 runs
// therefore fall back to their run id as the link label.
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

  return {
    analyses: analyses.data?.analysis_runs ?? [],
    // Names only label a link the row already has, so a failed or still-loading run list
    // degrades to the raw id instead of failing the table that did load.
    runNames: new Map((runs.data?.runs ?? []).map((run) => [run.id, run.name])),
    isLoading: analyses.isPending,
    isError: analyses.isError,
    error: analyses.error,
    refetch: () => {
      void Promise.all([analyses.refetch(), runs.refetch()]);
    },
  };
}
