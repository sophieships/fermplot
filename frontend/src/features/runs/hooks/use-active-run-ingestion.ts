import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { ingestionsAPI, type RunIngestionHistoryResponse } from '@/lib/api/endpoints/ingestions';
import { isAccessRefusal } from '@/lib/api/errors';
import { boundedStatusRetry, OPEN_JOB_STATUSES } from '@/lib/ingestion-polling';
import { runKeys } from '@/lib/run-query-keys';
import { OpenIngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const POLL_MS = 2000;

function activeJob(history: RunIngestionHistoryResponse | undefined) {
  return history?.jobs.find((job) => OPEN_JOB_STATUSES.has(job.status)) ?? null;
}

export function useRunIngestions(runId: string, layoutJobId?: string) {
  const { scopeKey } = useCurrentUser();
  const key = runKeys.ingestions(scopeKey, runId);
  return useQuery({
    queryKey: layoutJobId ? [...key, 'reprocess', layoutJobId] : key,
    queryFn: ({ signal }) =>
      ingestionsAPI.listForRun(
        runId,
        layoutJobId ? { kind: 'reprocess', status: OpenIngestionJobStatusSchema.options } : {},
        { signal }
      ),
    ...boundedStatusRetry((error) => !isAccessRefusal(error)),
    refetchInterval: ({ state }) =>
      state.status === 'error' || activeJob(state.data) === null ? false : POLL_MS,
  });
}

/** The run's newest unfinished ingestion job; `onSettled` fires once it finishes. */
export function useActiveRunIngestion(runId: string, onSettled: () => void) {
  const query = useRunIngestions(runId);
  const active = isAccessRefusal(query.error) ? null : activeJob(query.data);

  const activeRunId = useRef<string | null>(null);
  const settled = useRef(onSettled);
  useEffect(() => {
    settled.current = onSettled;
  });
  useEffect(() => {
    if (activeRunId.current === runId && active === null) settled.current();
    activeRunId.current = active === null ? null : runId;
  }, [active, runId]);

  const latest = query.isError ? undefined : query.data?.jobs[0];
  return {
    job: active,
    failedJobId: latest?.status === 'failed' || latest?.status === 'dead_letter' ? latest.id : null,
    unreadable: active !== null && query.isError,
    error: query.error,
    rechecking: query.isFetching,
    recheck: () => void query.refetch(),
  };
}
