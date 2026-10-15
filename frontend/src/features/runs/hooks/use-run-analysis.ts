'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { isAPIError, isNetworkError, isTimeoutError, isValidationError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { DEFAULT_QUALITY_FILTER, qualityParam } from '@/lib/quality';
import type { AnalysisWarning } from '@/lib/validation/analysis.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { countLabel } from '@/lib/count-label';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

// Query keys embed scopeKey so a workspace switch does not serve the previous workspace's rows.

export const ANALYSIS_RUN_PAGE_SIZE = 20;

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
// must not share the tab's page to render one line. The previous page of the same run is
// placeholder data so the pagination control does not unmount under the click that moved it.
export function useRunAnalysisRuns(
  runId: string,
  limit: number = ANALYSIS_RUN_PAGE_SIZE,
  offset: number = 0
) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['analysis', scopeKey, runId, 'runs', { limit, offset }],
    queryFn: () => analysisAPI.list({ run_id: runId, limit, offset }),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey && previousQuery.queryKey[2] === runId
        ? previous
        : undefined,
  });
}

function derivedMetricsQuery(scopeKey: string, runId: string, qualityFilter: string) {
  return {
    queryKey: ['analysis', scopeKey, runId, 'derived', qualityFilter],
    queryFn: () => analysisAPI.derivedMetrics(runId, { quality: qualityFilter }),
  };
}

export function useRunAnalysis(
  runId: string,
  quality: readonly Quality[] | null,
  historyOffset: number = 0
) {
  const { principal, scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const analysisRuns = useRunAnalysisRuns(runId, ANALYSIS_RUN_PAGE_SIZE, historyOffset);
  const firstQuality = quality ?? DEFAULT_QUALITY_FILTER;
  const firstRead = useQuery(derivedMetricsQuery(scopeKey, runId, qualityParam(firstQuality)));
  // With no selection the tab opens on the filter the run's newest derived metrics were
  // computed under, which the first read reports.
  const newestComputed = quality === null ? firstRead.data?.computed_quality_filters[0] : undefined;
  const effectiveQuality = newestComputed ?? firstQuality;
  const qualityFilter = qualityParam(effectiveQuality);
  const needsSecondRead = qualityFilter !== qualityParam(firstQuality);
  const secondRead = useQuery({
    ...derivedMetricsQuery(scopeKey, runId, qualityFilter),
    enabled: needsSecondRead,
  });
  const derivedMetrics = needsSecondRead ? secondRead : firstRead;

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
      toast.success(`Recomputed ${countLabel(count, 'derived metric')}.`);
    },
    onError: onWriteError('recompute'),
  });

  return {
    quality: effectiveQuality,
    metrics: derivedMetrics.data?.metrics ?? [],
    requestedQualityFilter: derivedMetrics.data?.requested_quality_filter,
    computedQualityFilters: derivedMetrics.data?.computed_quality_filters ?? [],
    analysisRuns: analysisRuns.data?.analysis_runs ?? [],
    historyTotal: analysisRuns.data?.total,
    // isPending, not isLoading: a paused (offline) query with no data reports isLoading false
    // and the tab would claim the run has no analysis.
    isMetricsLoading: derivedMetrics.isPending,
    metricsError: derivedMetrics.isError ? derivedMetrics.error : null,
    isHistoryLoading: analysisRuns.isPending,
    historyError: analysisRuns.isError ? analysisRuns.error : null,
    refetch: () => {
      // The first read decides which filter the second asks for, so a retry re-reads both.
      const reads = needsSecondRead ? [firstRead, secondRead] : [firstRead];
      void Promise.all([...reads.map((read) => read.refetch()), analysisRuns.refetch()]);
    },
    // The active workspace's role, not principal.roles: that is what
    // require_workspace_scientist compares against.
    canRunAnalysis: permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist'),
    recompute,
  };
}
