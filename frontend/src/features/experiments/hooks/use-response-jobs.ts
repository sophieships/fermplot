'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { isAPIError } from '@/lib/api/errors';
import {
  JOB_PAGE_SIZE,
  type RecomputeRequest,
  type ResponseJobState,
  TERMINAL_JOB_STATES,
} from '@/lib/validation/experiment-responses.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { isExperimentAccessError } from '../lib/experiment-utils';

export const FAST_POLL_MS = 2_000;
export const SLOW_POLL_MS = 10_000;
export const SLOW_POLL_AFTER_MS = 30_000;

export function isJobActive(job: { state: ResponseJobState }): boolean {
  return !TERMINAL_JOB_STATES.includes(job.state);
}

const retry = (attempt: number, error: unknown) => !isExperimentAccessError(error) && attempt < 1;

/** Polls only while a job can still change, and only in a visible tab. */
export function useActivePollInterval() {
  const activeSince = useRef<number | null>(null);
  return useCallback((active: boolean) => {
    if (!active) {
      activeSince.current = null;
      return false as const;
    }
    activeSince.current ??= Date.now();
    return Date.now() - activeSince.current >= SLOW_POLL_AFTER_MS ? SLOW_POLL_MS : FAST_POLL_MS;
  }, []);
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
    retry,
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
    retry,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) =>
      interval(query.state.data !== undefined && isJobActive(query.state.data)),
  });
}

const ErrorDetailSchema = z.object({
  detail: z.object({
    code: z.string(),
    errors: z
      .array(z.object({ pointer: z.string(), code: z.string() }))
      .max(100)
      .optional(),
    available: z.number().int().nonnegative().optional(),
    requested: z.number().int().nonnegative().optional(),
  }),
});

const jobDiagnostics: Record<string, string> = {
  run_archived: 'Archived runs cannot be recomputed.',
  run_not_in_study: 'This run is neither a study member nor a labeled reference.',
  response_retired: 'This response has been retired. Reload the results.',
  response_version_stale: 'This response has a newer version. Reload the results.',
  metric_not_approved: 'This metric is not covered by the approved plan.',
  output_conversion_not_approved: 'This output unit is not covered by the approved plan.',
};
const jobFailures: Record<string, string> = {
  pilot_plan_inactive: 'No approved plan is active, so nothing can be computed.',
  pilot_plan_stale: 'The approved plan predates the current unit catalogue.',
  pilot_plan_changed: 'The approved plan changed while the request was admitted. Try again.',
  experiment_not_editable: 'Only planned or active studies accept a recompute.',
  selection_too_large: 'Select fewer runs or responses.',
  queue_capacity_exceeded: 'The workspace queue is full. Select fewer runs or responses.',
  selection_ineligible: 'Nothing was queued. Review the selected runs and responses.',
};

export type JobCommand =
  | { kind: 'recompute'; body: RecomputeRequest; etag: string }
  | { kind: 'cancel'; jobId: string; etag: string };

/**
 * A committed command keeps its idempotency key so a retry after an uncertain result replays the
 * original request instead of queuing a second batch.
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
  const [diagnostics, setDiagnostics] = useState<string[]>([]);
  const [conflict, setConflict] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [retryable, setRetryable] = useState(false);
  const pending = useRef<{ command: JobCommand; key: string } | null>(null);
  const setPending = useCallback((value: { command: JobCommand; key: string } | null) => {
    pending.current = value;
    setRetryable(value !== null);
  }, []);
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
    setConflict(false);
    setMessage(null);
  }, []);

  async function run(command: JobCommand): Promise<boolean> {
    if (controller.current) return false;
    const key = pending.current?.key ?? `ui-${crypto.randomUUID()}`;
    setPending({ command, key });
    setBusy(true);
    reset();
    const request = new AbortController();
    controller.current = request;
    try {
      const receipt =
        command.kind === 'recompute'
          ? await experimentResponsesAPI.recompute(experimentId, command.body, key, command.etag, {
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
      if (!mounted.current || request.signal.aborted) return false;
      setMessage(
        command.kind === 'recompute'
          ? `Queued batch ${receipt.result.id}. Values stay unchanged until a job succeeds.`
          : 'Cancellation requested. The job stops at its next checkpoint.'
      );
      return true;
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return false;
      if (isAPIError(failure) && [401, 403, 404].includes(failure.status)) {
        setPending(null);
        onDenied();
        void client.resetQueries({ queryKey: ['experiment', scopeKey, experimentId] });
        return false;
      }
      const parsed = isAPIError(failure) ? ErrorDetailSchema.safeParse(failure.body) : null;
      const detail = parsed?.success ? parsed.data.detail : null;
      if (isAPIError(failure) && failure.status === 412) {
        setPending(null);
        setConflict(true);
        setError(
          command.kind === 'recompute'
            ? 'This study changed. Reload the results and review the selection before requesting a recompute.'
            : 'This job changed. Reload the job and review its state before cancelling.'
        );
      } else if (isAPIError(failure) && failure.status === 422) {
        setPending(null);
        setError('The server refused this selection. Reload the results and choose again.');
      } else if (isAPIError(failure) && failure.status < 500) {
        setPending(null);
        setError(
          (detail?.code && jobFailures[detail.code]) ??
            (command.kind === 'recompute'
              ? 'Nothing was queued. Review the selection and try again.'
              : 'Nothing was cancelled. Reload the job and try again.')
        );
        setDiagnostics(
          (detail?.errors ?? []).map(
            (item) => `${item.pointer}: ${jobDiagnostics[item.code] ?? 'Review this selection.'}`
          )
        );
      } else
        setError(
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
    conflict,
    message,
    pendingRetry: retryable,
    run,
    reset,
  };
}
