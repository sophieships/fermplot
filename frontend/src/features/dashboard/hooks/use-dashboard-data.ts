'use client';

import { useQuery } from '@tanstack/react-query';
import { activityAPI } from '@/lib/api/endpoints/activity';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Every query key embeds scopeKey so a workspace switch cannot serve the previous workspace's cache.

export const ACTIVITY_SOURCE_LIMIT = 10;

export const STATS_WINDOW_DAYS = 7;

export const USAGE_WINDOW_DAYS = 14;

export function utcDayKeys(now: Date, days: number): string[] {
  const end = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  return Array.from({ length: days }, (_, index) =>
    new Date(end - (days - 1 - index) * 86_400_000).toISOString().slice(0, 10)
  );
}

/** Midnight UTC on the oldest of `dayKeys`; changes once a day, so the query key holding it does too. */
export function windowStart(dayKeys: string[]): string {
  return `${dayKeys[0]}T00:00:00Z`;
}

// isPending, not isLoading: a paused (offline) query reports isLoading false with data still
// undefined, and the widgets would render their success branch and call the workspace empty.

/** Exported so the analytics breakdown shares this cache entry with the runs KPI. */
export function useWorkspaceRunFacets() {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['dashboard', scopeKey, 'facets', 'all'],
    queryFn: () => runsAPI.facets(),
  });
}

export function useDashboardStats() {
  const { scopeKey } = useCurrentUser();
  const since = windowStart(utcDayKeys(new Date(), STATS_WINDOW_DAYS));

  const runs = useWorkspaceRunFacets();
  const completedRuns = useQuery({
    queryKey: ['dashboard', scopeKey, 'facets', 'completed'],
    queryFn: () => runsAPI.facets({ status: ['completed'] }),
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

/** Daily counts from `GET /api/activity`: sampling the 200-row list pages clipped a busy day at 200 (#534). */
export function useDashboardUsage() {
  const { scopeKey } = useCurrentUser();
  const since = windowStart(utcDayKeys(new Date(), USAGE_WINDOW_DAYS));

  const activity = useQuery({
    queryKey: ['dashboard', scopeKey, 'activity', { since }],
    queryFn: () => activityAPI.get({ since }),
  });

  return {
    buckets: activity.data?.days ?? [],
    isLoading: activity.isPending,
    isError: activity.isError,
    error: activity.error,
    refetch: () => {
      void activity.refetch();
    },
  };
}
