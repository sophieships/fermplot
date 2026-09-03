'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { isAPIError, isNetworkError, isTimeoutError, isValidationError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { AnalysisWarning } from '@/lib/validation/analysis.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

// Query keys embed scopeKey so a workspace switch does not serve the previous workspace's rows.

export const DEFAULT_ANALYSIS_QUALITY: readonly Quality[] = ['good', 'suspect'];

export const ANALYSIS_RUN_HISTORY_LIMIT = 20;

export function qualityParam(qualities: readonly Quality[]): string {
  return qualities.join(',');
}

export const ANALYSIS_WRITE_DENIED = 'Running analysis needs the scientist role in this workspace.';

export const ANALYSIS_READ_DENIED =
  "You no longer have access to this run's analysis in this workspace.";

// The 403 from `require_workspace_role` (`backend/app/core/authorization.py`) carries
// `detail: {"code": ...}`, an object the shared extractor cannot turn into a sentence.
export function analysisErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}

// Both writes commit before they serialize a response (`analysis_results.py`,
// `derived_metrics.py`), so a timeout or a rejected response body leaves the server
// changed. A rejected request body (`parseRequest`, `endpoints/analysis.ts`) never reached it.
function writeOutcomeUnknown(error: unknown): boolean {
  if (isTimeoutError(error) || isNetworkError(error)) return true;
  return isValidationError(error) && error.message === 'Response validation failed';
}

function firstWarningMessage(warnings: readonly AnalysisWarning[] | null | undefined): string {
  return warnings && warnings.length > 0 ? ` ${warnings[0].message}` : '';
}

// `limit` is part of the key: every row carries its whole `results` tree, so the overview
// must not share the tab's 20-row query to render one line.
export function useRunAnalysisRuns(runId: string, limit: number = ANALYSIS_RUN_HISTORY_LIMIT) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['analysis', scopeKey, runId, 'runs', { limit }],
    queryFn: async () => {
      try {
        return await analysisAPI.list({ run_id: runId, limit });
      } catch (error) {
        // Logged here: the UI only shows a sentence. `retry: 1` (`lib/query-client.ts`) means two
        // records per visible failure.
        logError(error, { runId, limit, operation: 'fetchRunAnalysisRuns' });
        throw error;
      }
    },
  });
}

export function useRunAnalysis(runId: string, quality: readonly Quality[]) {
  const { principal, scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const qualityFilter = qualityParam(quality);

  const derivedMetrics = useQuery({
    queryKey: ['analysis', scopeKey, runId, 'derived', qualityFilter],
    queryFn: async () => {
      try {
        return await analysisAPI.derivedMetrics(runId, { quality: qualityFilter });
      } catch (error) {
        logError(error, { runId, qualityFilter, operation: 'fetchDerivedMetrics' });
        throw error;
      }
    },
  });

  const analysisRuns = useRunAnalysisRuns(runId);

  const invalidateRunAnalysis = () => {
    // The whole run prefix: the quality selection can change between a write starting and
    // settling.
    void queryClient.invalidateQueries({ queryKey: ['analysis', scopeKey, runId] });
    // The analytics listings hold the same row and the default staleTime is 5 minutes.
    void queryClient.invalidateQueries({ queryKey: ['analytics', scopeKey, 'analysis-runs'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard', scopeKey, 'analysis-runs'] });
  };

  const onWriteError = (operation: string) => (error: Error) => {
    logError(error, { runId, qualityFilter, operation });
    const message = analysisErrorMessage(error, ANALYSIS_WRITE_DENIED);
    toast.error(
      writeOutcomeUnknown(error)
        ? `${message} The run may still have been analysed — this tab has been refreshed to show what landed.`
        : message
    );
  };

  const runAnalysis = useMutation({
    mutationFn: () => analysisAPI.create({ run_id: runId, quality: qualityFilter }),
    // onSettled, not onSuccess: the write commits before it serializes, so a failed response
    // can still have changed the server.
    onSettled: invalidateRunAnalysis,
    onSuccess: (analysisRun) => {
      const warnings = analysisRun.warnings ?? [];
      if (warnings.length > 0) {
        // A run with no mappable measurement roles returns 200 "completed" and produces nothing.
        toast.warning(
          `Analysis run recorded with ${warnings.length} ${
            warnings.length === 1 ? 'warning' : 'warnings'
          }.${firstWarningMessage(warnings)}`
        );
        return;
      }
      toast.success('Analysis run recorded.');
    },
    onError: onWriteError('runAnalysis'),
  });

  const recompute = useMutation({
    mutationFn: () => analysisAPI.recompute(runId, { quality: qualityFilter }),
    onSettled: invalidateRunAnalysis,
    onSuccess: (response) => {
      const count = response.metrics.length;
      if (count === 0) {
        const warnings = response.analysis_run.warnings ?? [];
        if (warnings.length === 0) {
          logError(new Error('Recompute produced no derived metrics and no warnings'), {
            runId,
            qualityFilter,
            analysisRunId: response.analysis_run.id,
            operation: 'recompute',
          });
        }
        toast.warning(`Recompute produced no derived metrics.${firstWarningMessage(warnings)}`);
        return;
      }
      toast.success(`Recomputed ${count} derived ${count === 1 ? 'metric' : 'metrics'}.`);
    },
    onError: onWriteError('recompute'),
  });

  return {
    metrics: derivedMetrics.data?.metrics ?? [],
    requestedQualityFilter: derivedMetrics.data?.requested_quality_filter,
    analysisRuns: analysisRuns.data?.analysis_runs ?? [],
    historyHasMore: analysisRuns.data?.has_more ?? false,
    historyTotal: analysisRuns.data?.total,
    historyLimit: ANALYSIS_RUN_HISTORY_LIMIT,
    // isPending, not isLoading: a paused (offline) query with no data reports isLoading false
    // and the tab would claim the run has no analysis.
    isMetricsLoading: derivedMetrics.isPending,
    metricsError: derivedMetrics.isError ? derivedMetrics.error : null,
    isHistoryLoading: analysisRuns.isPending,
    historyError: analysisRuns.isError ? analysisRuns.error : null,
    refetch: () => {
      void Promise.all([derivedMetrics.refetch(), analysisRuns.refetch()]);
    },
    // The active workspace's role, not principal.roles: that is what
    // require_workspace_scientist compares against.
    canRunAnalysis: permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist'),
    runAnalysis,
    recompute,
  };
}
