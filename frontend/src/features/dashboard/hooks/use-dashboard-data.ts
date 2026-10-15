'use client';

import { useQuery } from '@tanstack/react-query';
import { activityAPI } from '@/lib/api/endpoints/activity';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

// Every query key embeds scopeKey so a workspace switch cannot serve the previous workspace's cache.

export const STATS_WINDOW_DAYS = 7;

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

export const DASHBOARD_LIST_LIMIT = 5;

export const ACTIVITY_EVENT_LIMIT = 6;

const FAILED_INGESTION_STATUSES = ['failed', 'dead_letter'] as const;

const OTHER_LISTED_EXPERIMENT_STATUSES = ['planned', 'completed', 'legacy'] as const;

export function useDashboardExperiments() {
  const { scopeKey } = useCurrentUser();

  const active = useQuery({
    queryKey: ['dashboard', scopeKey, 'experiments', 'active'],
    queryFn: () => experimentsAPI.list({ status: ['active'], limit: DASHBOARD_LIST_LIMIT }),
  });
  const others = useQuery({
    queryKey: ['dashboard', scopeKey, 'experiments', 'others'],
    queryFn: () =>
      experimentsAPI.list({
        status: OTHER_LISTED_EXPERIMENT_STATUSES,
        limit: DASHBOARD_LIST_LIMIT,
      }),
  });

  // The two lists are separate snapshots, so an experiment that changed status between them
  // can be in both.
  const activeIds = new Set((active.data?.experiments ?? []).map((experiment) => experiment.id));
  const experiments = [
    ...(active.data?.experiments ?? []),
    ...(others.data?.experiments ?? []).filter((experiment) => !activeIds.has(experiment.id)),
  ].slice(0, DASHBOARD_LIST_LIMIT);

  return {
    experiments,
    activeTotal: active.data?.total,
    isLoading: active.isPending || others.isPending,
    isError: active.isError || others.isError,
    error: active.error ?? others.error,
    refetch: () => {
      void Promise.all([active.refetch(), others.refetch()]);
    },
  };
}

export function useNeedsAttention() {
  const { scopeKey } = useCurrentUser();

  const failed = useQuery({
    queryKey: ['dashboard', scopeKey, 'ingestions', 'failed'],
    queryFn: () =>
      ingestionsAPI.list({ status: FAILED_INGESTION_STATUSES, limit: DASHBOARD_LIST_LIMIT }),
  });
  const flagged = useQuery({
    queryKey: ['dashboard', scopeKey, 'runs', 'flagged'],
    queryFn: () =>
      runsAPI.list({
        flagged: true,
        sort: 'created_at',
        order: 'desc',
        limit: DASHBOARD_LIST_LIMIT,
      }),
  });
  const flaggedIds = flagged.data?.runs.map((run) => run.id) ?? [];
  const quality = useQuery({
    queryKey: ['dashboard', scopeKey, 'runs', 'flagged-quality', flaggedIds],
    queryFn: () => runsAPI.summary({ ids: flaggedIds }),
    enabled: flaggedIds.length > 0,
  });

  const qualityByRun = new Map(
    (quality.data?.runs ?? []).map((entry) => [entry.run_id, entry.quality])
  );

  return {
    failedIngestions: failed.data?.jobs ?? [],
    failedTotal: failed.data?.total ?? 0,
    flaggedRuns: (flagged.data?.runs ?? []).map((run) => ({
      id: run.id,
      name: run.name,
      quality: qualityByRun.get(run.id) ?? null,
    })),
    flaggedTotal: flagged.data?.total ?? 0,
    isLoading: failed.isPending || flagged.isPending,
    isError: failed.isError || flagged.isError || quality.isError,
    error: failed.error ?? flagged.error ?? quality.error,
    refetch: () => {
      // The quality query has no run ids to ask about until flagged runs exist.
      void Promise.all([
        failed.refetch(),
        flagged.refetch(),
        ...(flaggedIds.length > 0 ? [quality.refetch()] : []),
      ]);
    },
  };
}

export function useDashboardActivity() {
  const { scopeKey } = useCurrentUser();

  const activity = useQuery({
    queryKey: ['dashboard', scopeKey, 'activity', { limit: ACTIVITY_EVENT_LIMIT }],
    queryFn: () => activityAPI.get({ limit: ACTIVITY_EVENT_LIMIT }),
  });

  return {
    events: activity.data?.events ?? [],
    isLoading: activity.isPending,
    isError: activity.isError,
    error: activity.error,
    refetch: () => {
      void activity.refetch();
    },
  };
}
