'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { analysisAPI } from '@/lib/api/endpoints/analysis';
import { isAPIError, isNetworkError, isTimeoutError, isValidationError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { AnalysisWarning } from '@/lib/validation/analysis.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';

// Query keys embed scopeKey (`${principal.id}:${active_workspace.id}`) for the same reason
// the dashboard and analytics ones do: a workspace switch must not serve the previous
// workspace's rows.

/**
 * The filter the backend applies when a request names none
 * (`DEFAULT_QUALITY_FILTER`, `backend/app/services/analysis_results.py:42`). Sending it
 * explicitly keeps the requested filter — and therefore which materialized rows match —
 * explicit in component state rather than implied by the server's default.
 */
export const DEFAULT_ANALYSIS_QUALITY: readonly Quality[] = ['good', 'suspect'];

/** Analysis runs the per-run history lists. */
export const ANALYSIS_RUN_HISTORY_LIMIT = 20;

// Mirrors WORKSPACE_ROLE_LEVEL in backend/app/core/authorization.py:19-24. The gate is the
// role on the *active workspace*, not principal.roles: that is what require_workspace_scientist
// compares against.
const WORKSPACE_ROLE_LEVEL = {
  viewer: 0,
  technician: 1,
  scientist: 2,
  admin: 3,
} as const;

/** The ladder position of a workspace role, or undefined for one this map has not heard of. */
function roleLevel(role: string | undefined): number | undefined {
  if (role === undefined) return undefined;
  return (WORKSPACE_ROLE_LEVEL as Record<string, number | undefined>)[role];
}

/**
 * Whether the server is actually enforcing workspace roles.
 *
 * `require_workspace_role` returns the principal unchecked while enforcement is dormant
 * (`backend/app/core/authorization.py:68-69`), but `/auth/me` resolves workspace context either
 * way (`get_principal_context`, `backend/app/core/auth.py:478-484`), so a role arrives even when
 * it means nothing. Gating on the role alone would disable the writes — and explain the block
 * with a rule the server is not applying — for a technician the API would accept.
 */
function workspaceEnforcementEnabled(): boolean {
  return process.env.NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED === 'true';
}

/**
 * The comma-separated form the `quality` query parameter and request bodies take — the one
 * place a set of qualities becomes a wire string, and canonical because the selection it
 * receives is rebuilt in vocabulary order.
 */
export function qualityParam(qualities: readonly Quality[]): string {
  return qualities.join(',');
}

/** The permission sentence a rejected write gets. */
export const ANALYSIS_WRITE_DENIED = 'Running analysis needs the scientist role in this workspace.';

/** The permission sentence a rejected *read* gets, wherever a run's analysis is displayed. */
export const ANALYSIS_READ_DENIED =
  "You no longer have access to this run's analysis in this workspace.";

/**
 * The most actionable sentence for an analysis failure.
 *
 * The status alone discriminates the 403: these five endpoints have one source of it,
 * `require_workspace_role` (`backend/app/core/authorization.py:70-76`), whose `detail` is
 * `{"code": "workspace_permission_denied"}` — so the wire body is that dict under a `detail`
 * key, an object no generic extractor can turn into a sentence. Everything else (a 422's
 * plain-string analysis diagnostic, a pydantic array detail, a Zod issue) the shared helper
 * already handles, so this does not reimplement a weaker version of it.
 */
export function analysisErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}

/**
 * Whether a failed write may nonetheless have been applied.
 *
 * Both writes commit before they serialize a response (`analysis_results.py:365` for a run,
 * `derived_metrics.py:203` for a recompute), so a timeout, a dropped connection, or a rejected
 * *response* body all leave the server changed while the client reports failure. A rejected
 * *request* body never reached the server; `parseRequest` (`endpoints/analysis.ts`) is the only
 * source of that on these paths, and its distinct message is what separates the two.
 */
function writeOutcomeUnknown(error: unknown): boolean {
  if (isTimeoutError(error) || isNetworkError(error)) return true;
  return isValidationError(error) && error.message === 'Response validation failed';
}

function firstWarningMessage(warnings: readonly AnalysisWarning[] | null | undefined): string {
  return warnings && warnings.length > 0 ? ` ${warnings[0].message}` : '';
}

/**
 * A run's analysis-run history, newest first.
 *
 * `limit` is part of the key so the overview summary can read one row while the tab reads a
 * page of them: every row carries its whole nested `results` tree (`AnalysisRunRead`), which
 * Zod then strips, so asking for 20 to render one line downloads 20 result sets for nothing.
 */
export function useRunAnalysisRuns(runId: string, limit: number = ANALYSIS_RUN_HISTORY_LIMIT) {
  const { scopeKey } = useCurrentUser();

  return useQuery({
    queryKey: ['analysis', scopeKey, runId, 'runs', { limit }],
    queryFn: async () => {
      try {
        return await analysisAPI.list({ run_id: runId, limit });
      } catch (error) {
        // Logged here rather than in the consumer: a 5xx or a response-schema break on this
        // endpoint is invisible to operators otherwise, since the UI only shows a sentence.
        // This app's query client sets `retry: 1` (`lib/query-client.ts`), so react-query calls
        // this twice for one visible failure — expect a pair of records per outage, over up to
        // six requests, since the API client retries underneath.
        // (react-query's own default is 3; changing ours changes the arithmetic here.)
        logError(error, { runId, limit, operation: 'fetchRunAnalysisRuns' });
        throw error;
      }
    },
  });
}

/**
 * Derived metrics and analysis-run history for one run, plus the two writes that produce
 * them.
 *
 * The two reads keep their own loading and error state: they fail independently, and
 * collapsing them would either blank a table that loaded or report a failure on the card that
 * did not suffer it.
 */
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
    // The whole run prefix, not the two visible keys: the quality selection can change between
    // a write starting and settling, so the key holding the rows it wrote may no longer be the
    // one on screen.
    void queryClient.invalidateQueries({ queryKey: ['analysis', scopeKey, runId] });
    // The workspace-wide analysis-run listings hold the same row this write just created, and
    // the client's default staleTime is 5 minutes, so without this the dashboard feed and the
    // analytics table keep omitting it.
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
    // onSettled, not onSuccess: both writes commit before they serialize their response
    // (`analysis_results.py:365` for the run, `derived_metrics.py:203` for a recompute), so a
    // timeout or a response-schema rejection can leave the server changed and the cache stale.
    onSettled: invalidateRunAnalysis,
    onSuccess: (analysisRun) => {
      const warnings = analysisRun.warnings ?? [];
      if (warnings.length > 0) {
        // A run with no mappable measurement roles still returns 200 with status "completed"
        // and produces nothing, so a bare success toast would be a lie by omission.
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
          // Materializing nothing without a single warning means the analysis produced result
          // specs that staging dropped, or a run-less analysis run — conditions no user can act
          // on and an operator needs to see.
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

  const workspaceRoleLevel = roleLevel(principal?.active_workspace?.role);

  return {
    metrics: derivedMetrics.data?.metrics ?? [],
    requestedQualityFilter: derivedMetrics.data?.requested_quality_filter,
    analysisRuns: analysisRuns.data?.analysis_runs ?? [],
    // The history is a window, not the whole record: conclusions drawn from it have to say so
    // when there are older runs it cannot see.
    historyHasMore: analysisRuns.data?.has_more ?? false,
    historyTotal: analysisRuns.data?.total,
    historyLimit: ANALYSIS_RUN_HISTORY_LIMIT,
    // isPending, not isLoading: react-query defines isLoading as isPending && isFetching, so a
    // query with no cached data that it has paused (offline) reports isLoading false — and the
    // tab would render its empty state and claim the run has no analysis.
    isMetricsLoading: derivedMetrics.isPending,
    metricsError: derivedMetrics.isError ? derivedMetrics.error : null,
    isHistoryLoading: analysisRuns.isPending,
    historyError: analysisRuns.isError ? analysisRuns.error : null,
    refetch: () => {
      void Promise.all([derivedMetrics.refetch(), analysisRuns.refetch()]);
    },
    // An unresolved role — auth still loading, an unregistered principal, or a workspace
    // selection still pending across several memberships — and a role this map has not heard of
    // both permit the attempt: the server decides, and a 403 lands in the error toast. The
    // unknown-role case is about drift from `authorization.py:19-24`, where a role added
    // backend-side would otherwise lock out a principal the backend allows.
    canRunAnalysis:
      !workspaceEnforcementEnabled() ||
      workspaceRoleLevel === undefined ||
      workspaceRoleLevel >= WORKSPACE_ROLE_LEVEL.scientist,
    runAnalysis,
    recompute,
  };
}
