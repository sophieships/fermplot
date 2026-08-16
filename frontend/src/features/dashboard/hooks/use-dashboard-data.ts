'use client';

import { useQuery } from '@tanstack/react-query';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Every query key below embeds scopeKey (`${principal.id}:${active_workspace.id}`) so a
// workspace switch cannot serve the previous workspace's cached runs or ingestions.

/** Rows pulled from each source before the feed merges and re-caps them (MAX_ITEMS). */
export const ACTIVITY_SOURCE_LIMIT = 10;

/** Window the "ingestions, last N days" KPI counts over. */
export const STATS_WINDOW_DAYS = 7;

/** Window the usage chart plots. */
export const USAGE_WINDOW_DAYS = 14;

// 200 is the page-size ceiling both /ingestions and /runs declare today. Nothing enforces
// the match: raising it backend-side silently under-samples, lowering it returns 422.
/** Rows the usage chart samples per source. */
export const USAGE_SAMPLE_CAP = 200;

/** The `days` UTC calendar days ending on `now`, oldest first, as `YYYY-MM-DD`. */
export function utcDayKeys(now: Date, days: number): string[] {
  const end = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  return Array.from({ length: days }, (_, index) =>
    new Date(end - (days - 1 - index) * 86_400_000).toISOString().slice(0, 10)
  );
}

/**
 * Midnight UTC on the oldest of `dayKeys`. Because `utcDayKeys` aligns to whole UTC days,
 * this string — and therefore the react-query key holding it — changes only once a day.
 */
export function windowStart(dayKeys: string[]): string {
  return `${dayKeys[0]}T00:00:00Z`;
}

// isPending rather than isLoading throughout: a query with no cached data that cannot run
// (offline, so react-query pauses it) reports isLoading false, and the widgets would then
// render their success branch and tell the user the workspace is empty.

/**
 * Unfiltered run facets for the active workspace. Exported so the analytics breakdown
 * shares this cache entry with the runs KPI instead of repeating the request.
 */
export function useWorkspaceRunFacets() {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['dashboard', scopeKey, 'facets', 'all'],
    queryFn: () => runsAPI.facets(),
  });
}

/** The three dashboard KPIs: runs, completed runs, and recent ingestions. */
export function useDashboardStats() {
  const { scopeKey } = useCurrentUser();
  const since = windowStart(utcDayKeys(new Date(), STATS_WINDOW_DAYS));

  const runs = useWorkspaceRunFacets();
  const completedRuns = useQuery({
    queryKey: ['dashboard', scopeKey, 'facets', 'completed'],
    queryFn: () => runsAPI.facets({ status: 'completed' }),
  });
  // limit=1 because only `total` is read; the job itself is never rendered.
  const ingestions = useQuery({
    queryKey: ['dashboard', scopeKey, 'ingestions', { since, limit: 1 }],
    queryFn: () => ingestionsAPI.list({ since, limit: 1 }),
  });

  return {
    runsTotal: runs.data?.total,
    completedRunsTotal: completedRuns.data?.total,
    recentIngestionsTotal: ingestions.data?.total,
    isLoading: runs.isPending || completedRuns.isPending || ingestions.isPending,
    isError: runs.isError || completedRuns.isError || ingestions.isError,
    error: runs.error ?? completedRuns.error ?? ingestions.error,
    refetch: () => {
      void Promise.all([runs.refetch(), completedRuns.refetch(), ingestions.refetch()]);
    },
  };
}

/** Newest rows from each activity source, left unmerged for the widget to interleave. */
export function useDashboardActivity() {
  const { scopeKey } = useCurrentUser();

  const runs = useQuery({
    queryKey: ['dashboard', scopeKey, 'runs', { limit: ACTIVITY_SOURCE_LIMIT }],
    queryFn: () => runsAPI.list({ limit: ACTIVITY_SOURCE_LIMIT }),
  });
  const ingestions = useQuery({
    queryKey: ['dashboard', scopeKey, 'ingestions', { limit: ACTIVITY_SOURCE_LIMIT }],
    queryFn: () => ingestionsAPI.list({ limit: ACTIVITY_SOURCE_LIMIT }),
  });
  const analysisRuns = useQuery({
    queryKey: ['dashboard', scopeKey, 'analysis-runs', { limit: ACTIVITY_SOURCE_LIMIT }],
    queryFn: () => analysisAPI.list({ limit: ACTIVITY_SOURCE_LIMIT }),
  });

  return {
    runs: runs.data?.runs ?? [],
    ingestions: ingestions.data?.jobs ?? [],
    analysisRuns: analysisRuns.data?.analysis_runs ?? [],
    isLoading: runs.isPending || ingestions.isPending || analysisRuns.isPending,
    isError: runs.isError || ingestions.isError || analysisRuns.isError,
    error: runs.error ?? ingestions.error ?? analysisRuns.error,
    refetch: () => {
      void Promise.all([runs.refetch(), ingestions.refetch(), analysisRuns.refetch()]);
    },
  };
}

/**
 * Timestamps for the usage chart plus the days they bucket into. The runs list has no
 * `since` filter, so its series only covers the newest `USAGE_SAMPLE_CAP` runs.
 */
export function useDashboardUsage() {
  const { scopeKey } = useCurrentUser();
  const days = utcDayKeys(new Date(), USAGE_WINDOW_DAYS);
  const since = windowStart(days);

  const ingestions = useQuery({
    queryKey: ['dashboard', scopeKey, 'ingestions', { since, limit: USAGE_SAMPLE_CAP }],
    queryFn: () => ingestionsAPI.list({ since, limit: USAGE_SAMPLE_CAP }),
  });
  const runs = useQuery({
    queryKey: ['dashboard', scopeKey, 'runs', { limit: USAGE_SAMPLE_CAP }],
    queryFn: () => runsAPI.list({ limit: USAGE_SAMPLE_CAP }),
  });

  return {
    days,
    ingestionTimestamps: (ingestions.data?.jobs ?? []).map((job) => job.created_at),
    runTimestamps: (runs.data?.runs ?? []).map((run) => run.created_at),
    isLoading: ingestions.isPending || runs.isPending,
    isError: ingestions.isError || runs.isError,
    error: ingestions.error ?? runs.error,
    refetch: () => {
      void Promise.all([ingestions.refetch(), runs.refetch()]);
    },
  };
}
