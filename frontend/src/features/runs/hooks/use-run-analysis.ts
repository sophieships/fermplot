'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { isAPIError } from '@/lib/api/errors';
import type { Quality } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`${principal.id}:${active_workspace.id}`) for the same reason
// the dashboard and analytics ones do: a workspace switch must not serve the previous
// workspace's rows.

/**
 * The filter the backend applies when a request names none
 * (`DEFAULT_QUALITY_FILTER`, `backend/app/services/analysis_results.py:42`). Sending it
 * explicitly keeps the requested filter — and therefore which materialized rows match —
 * visible in the URL-free UI state rather than implied.
 */
export const DEFAULT_ANALYSIS_QUALITY: readonly Quality[] = ['good', 'suspect'];

/** Analysis runs the per-run history lists. */
export const ANALYSIS_RUN_HISTORY_LIMIT = 20;

// Mirrors WORKSPACE_ROLE_LEVEL in backend/app/core/authorization.py:19-24. The gate is the
// role on the *active workspace*, not principal.roles: that is what require_workspace_scientist
// compares against.
const WORKSPACE_ROLE_LEVEL: Record<string, number> = {
  viewer: 0,
  technician: 1,
  scientist: 2,
  admin: 3,
};

/** The comma-separated form the `quality` query parameter and request bodies take. */
export function qualityParam(qualities: readonly Quality[]): string {
  return qualities.join(',');
}

function analysisErrorMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 403) {
      return 'Running analysis needs the scientist role in this workspace.';
    }
    // 422 carries the analysis diagnostic (a missing role, an unusable quality filter) as a
    // plain string; a workspace 403/404 carries a `{code}` object, handled above or below.
    const detail = (error.body as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === 'string' && detail.length > 0) return detail;
    return error.message;
  }
  return error instanceof Error ? error.message : 'The analysis request failed.';
}

/**
 * A run's analysis-run history, on the key the Analysis tab reads, so the overview summary
 * and the tab share one cache entry instead of requesting the history twice.
 *
 * `isPending` rather than `isLoading` at the call sites: a query with no cached data that
 * react-query has paused (offline) reports `isLoading` false, and a consumer would then claim
 * the run has no analysis.
 */
export function useRunAnalysisRuns(runId: string) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['analysis', scopeKey, runId, 'runs'],
    queryFn: () => analysisAPI.list({ run_id: runId, limit: ANALYSIS_RUN_HISTORY_LIMIT }),
  });
}

/**
 * Derived metrics and analysis-run history for one run, plus the two writes that produce
 * them.
 */
export function useRunAnalysis(runId: string, quality: readonly Quality[]) {
  const { principal, scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const qualityFilter = qualityParam(quality);

  const derivedMetrics = useQuery({
    queryKey: ['analysis', scopeKey, runId, 'derived', qualityFilter],
    queryFn: () => analysisAPI.derivedMetrics(runId, { quality: qualityFilter }),
  });

  const analysisRuns = useRunAnalysisRuns(runId);

  // The whole run prefix, not the two visible keys: a write appends rows for the quality
  // filter it ran under, which may be any of the cached selections, and it always appends to
  // the history.
  const invalidateRunAnalysis = () =>
    queryClient.invalidateQueries({ queryKey: ['analysis', scopeKey, runId] });

  const runAnalysis = useMutation({
    mutationFn: () => analysisAPI.create({ run_id: runId, quality: qualityFilter }),
    onSuccess: () => {
      void invalidateRunAnalysis();
      toast.success('Analysis run recorded.');
    },
    onError: (error: Error) => toast.error(analysisErrorMessage(error)),
  });

  const recompute = useMutation({
    mutationFn: () => analysisAPI.recompute(runId, { quality: qualityFilter }),
    onSuccess: (response) => {
      void invalidateRunAnalysis();
      toast.success(`Recomputed ${response.metrics.length} derived metrics.`);
    },
    onError: (error: Error) => toast.error(analysisErrorMessage(error)),
  });

  const workspaceRole = principal?.active_workspace?.role;

  return {
    metrics: derivedMetrics.data?.metrics ?? [],
    requestedQualityFilter: derivedMetrics.data?.requested_quality_filter,
    analysisRuns: analysisRuns.data?.analysis_runs ?? [],
    isLoading: derivedMetrics.isPending || analysisRuns.isPending,
    isError: derivedMetrics.isError || analysisRuns.isError,
    error: derivedMetrics.error ?? analysisRuns.error,
    refetch: () => {
      void Promise.all([derivedMetrics.refetch(), analysisRuns.refetch()]);
    },
    // Unknown role (no resolved active workspace, so workspace enforcement is dormant or a
    // selection is still pending) permits the attempt: the server decides, and a 403 lands
    // in the error toast rather than a control that lies about what the principal may do.
    canRunAnalysis:
      workspaceRole === undefined
        ? true
        : (WORKSPACE_ROLE_LEVEL[workspaceRole] ?? -1) >= WORKSPACE_ROLE_LEVEL.scientist,
    runAnalysis,
    recompute,
  };
}
