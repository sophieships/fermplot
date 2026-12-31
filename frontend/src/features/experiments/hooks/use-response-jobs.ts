import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { useActivePollInterval } from '@/hooks/use-active-poll-interval';
import { commandSignature } from '@/hooks/use-command-replay';
import {
  experimentResponsesAPI,
  type ResponseJob,
  type ResponseJobState,
} from '@/lib/api/endpoints/experiment-responses';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import { logError } from '@/lib/error-utils';
import { retryUnlessRefused } from '@/lib/query-client';
import { processStatusMeta } from '@/lib/status';
import { CountSchema } from '@/lib/validation/common.schema';
import type { RecomputeRequest } from '@/lib/validation/experiment-responses.schema';
import type { RefreshRequest } from '@/lib/validation/response-history.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export const JOB_PAGE_SIZE = 50;

export function isJobActive(job: { state: ResponseJobState }): boolean {
  return job.state === 'queued' || job.state === 'running';
}

export function useResponseJobs(
  experimentId: string,
  offset: number,
  state: ResponseJobState | undefined,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  const interval = useActivePollInterval();
  const params = { offset, limit: JOB_PAGE_SIZE, ...(state ? { state } : {}) };
  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'response-jobs', params],
    queryFn: ({ signal }) => experimentResponsesAPI.jobs(experimentId, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) => interval(Boolean(query.state.data?.jobs.some(isJobActive))),
  });
}

export function useResponseJob(jobId: string | null, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const interval = useActivePollInterval();
  return useQuery({
    queryKey: ['response-job', scopeKey, jobId],
    queryFn: ({ signal }) => experimentResponsesAPI.job(jobId!, { signal }),
    enabled: enabled && jobId !== null,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) =>
      interval(query.state.data !== undefined && isJobActive(query.state.data)),
  });
}

const ErrorDetailSchema = z.object({
  code: z.string(),
  metric_code: z.string().optional(),
  errors: z
    .array(z.object({ pointer: z.string(), code: z.string() }))
    .max(100)
    .optional(),
  available: CountSchema.optional(),
  requested: CountSchema.optional(),
});

const jobDiagnostics: Record<string, string> = {
  run_archived: 'Archived runs cannot be recomputed.',
  run_not_in_study: 'This run is neither an experiment member nor a labeled reference.',
  response_retired: 'This response has been retired. Reload the results.',
  response_version_stale: 'This response has a newer version. Reload the results.',
  metric_not_approved: 'This metric is not covered by the approved plan.',
  run_fact_metric_unapproved: 'This run channel is not covered by the approved plan.',
  output_conversion_not_approved: 'This output unit is not covered by the approved plan.',
};
const jobFailures: Record<string, string> = {
  ...SHARED_REFUSALS,
  pilot_plan_inactive:
    'Ask an administrator to activate a reviewed catalog plan before computing results.',
  pilot_plan_stale: 'The approved plan predates the current unit catalog.',
  pilot_plan_changed: 'The approved plan changed while the request was admitted. Try again.',
  experiment_not_editable: 'Only planned or active experiments accept a recompute.',
  selection_too_large: 'Select fewer runs or responses.',
  queue_capacity_exceeded: 'The workspace queue is full. Select fewer runs or responses.',
  selection_ineligible: 'Nothing was queued. Review the selected runs and responses.',
};

function cancelMessage(job: ResponseJob | null): string {
  if (job === null) return 'Cancellation requested. Reload the jobs to see its state.';
  if (job.state === 'cancelled') return 'Job canceled.';
  if (isJobActive(job)) return 'Cancellation requested. The job stops at its next checkpoint.';
  if (job.state !== 'succeeded' && job.state !== 'failed')
    return 'Reload the jobs to confirm the cancellation status.';
  return `Nothing was canceled: the job already ${processStatusMeta(job.state).label.toLowerCase()}.`;
}

export type JobCommand =
  | { kind: 'refresh'; body: RefreshRequest; etag: string }
  | { kind: 'recompute'; body: RecomputeRequest; etag: string }
  | { kind: 'cancel'; jobId: string; etag: string };

const EARLIER_UNCONFIRMED =
  ' The earlier request was never confirmed; the job list shows whether it was queued.';

function jobCommandSignature(command: JobCommand): string {
  return commandSignature(command.kind, command);
}

/**
 * An uncertain command keeps its idempotency key, so retrying exactly that command replays it
 * instead of queuing a second batch. Any other command gets its own key.
 */
export function useResponseJobCommand({
  experimentId,
  onDenied,
}: {
  experimentId: string;
  onDenied: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [metricCode, setMetricCode] = useState<string | null>(null);
  const [diagnostics, setDiagnostics] = useState<string[]>([]);
  const [conflict, setConflict] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [pendingSignature, setPendingSignature] = useState<string | null>(null);
  const pending = useRef<{ command: JobCommand; signature: string; key: string } | null>(null);
  const setPending = useCallback(
    (value: { command: JobCommand; signature: string; key: string } | null) => {
      pending.current = value;
      setPendingSignature(value?.signature ?? null);
    },
    []
  );
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);
  const reset = useCallback(() => {
    setError(null);
    setDiagnostics([]);
    setMetricCode(null);
    setConflict(false);
    setMessage(null);
  }, []);

  async function run(command: JobCommand): Promise<boolean> {
    if (controller.current) return false;
    const signature = jobCommandSignature(command);
    const replay = pending.current?.signature === signature ? pending.current : null;
    const earlier = pending.current !== null && replay === null ? EARLIER_UNCONFIRMED : '';
    const key = replay?.key ?? newIdempotencyKey();
    setPending({ command, signature, key });
    setBusy(true);
    reset();
    const request = new AbortController();
    controller.current = request;
    try {
      const receipt =
        command.kind !== 'cancel'
          ? await (command.kind === 'refresh'
              ? experimentResponsesAPI.refresh
              : experimentResponsesAPI.recompute)(experimentId, command.body, key, command.etag, {
              signal: request.signal,
            })
          : await experimentResponsesAPI.cancelJob(command.jobId, key, command.etag, {
              signal: request.signal,
            });
      if (!mounted.current || request.signal.aborted) return false;
      setPending(null);
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'response-jobs'],
      });
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'matrix'],
      });
      await client.invalidateQueries({ queryKey: ['response-job', scopeKey] });
      const cancelled =
        command.kind === 'cancel'
          ? await experimentResponsesAPI
              .job(command.jobId, { signal: request.signal })
              .catch((readError: unknown) => {
                logError(readError, { context: 'useResponseJobCommand.cancel' });
                return null;
              })
          : null;
      if (!mounted.current || request.signal.aborted) return false;
      setMessage(
        (command.kind !== 'cancel'
          ? `Queued batch ${receipt.result.id}. Values stay unchanged until a job succeeds.`
          : cancelMessage(cancelled)) + earlier
      );
      return true;
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return false;
      if (isAccessRefusal(failure)) {
        setPending(null);
        onDenied();
        void client.resetQueries({ queryKey: ['experiment', scopeKey, experimentId] });
        return false;
      }
      if (earlier)
        void client.invalidateQueries({
          queryKey: ['experiment', scopeKey, experimentId, 'response-jobs'],
        });
      const fail = (text: string) => setError(text + earlier);
      const detail = isAPIError(failure) ? problemDetail(failure.body, ErrorDetailSchema) : null;
      if (isAPIError(failure) && failure.status === 412) {
        setPending(null);
        setConflict(true);
        fail(
          command.kind !== 'cancel'
            ? 'This experiment changed. Reload the results and review the selection before requesting a recompute.'
            : 'This job changed. Reload the job and review its state before cancelling.'
        );
      } else if (isAPIError(failure) && failure.status === 422) {
        setPending(null);
        fail('The server refused this selection. Reload the results and choose again.');
      } else if (isAPIError(failure) && failure.status < 500) {
        setPending(null);
        if (detail?.metric_code) {
          setMetricCode(detail.metric_code);
          fail(
            `${detail.metric_code} needs calculation approval from an installation administrator.`
          );
          return false;
        }
        fail(
          (detail?.code && jobFailures[detail.code]) ??
            (command.kind !== 'cancel'
              ? 'Nothing was queued. Review the selection and try again.'
              : 'Nothing was canceled. Reload the job and try again.')
        );
        setDiagnostics(
          (detail?.errors ?? []).map(
            (item) => `${item.pointer}: ${jobDiagnostics[item.code] ?? 'Review this selection.'}`
          )
        );
      } else
        fail(
          'The result could not be confirmed. Retry safely: the same request is never queued twice.'
        );
      return false;
    } finally {
      if (controller.current === request) {
        controller.current = null;
        if (mounted.current) setBusy(false);
      }
    }
  }

  return {
    busy,
    error,
    diagnostics,
    metricCode,
    conflict,
    message,
    pendingRetry: pendingSignature !== null,
    isPending: (command: JobCommand) => pendingSignature === jobCommandSignature(command),
    discardPending: () => setPending(null),
    retryPending: () => (pending.current ? run(pending.current.command) : Promise.resolve(false)),
    run,
    reset,
  };
}
