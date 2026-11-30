'use client';

import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import {
  boundedStatusRetry,
  OPEN_JOB_STATUSES,
  TERMINAL_JOB_STATUSES,
} from '@/features/upload/ingestion-polling';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAccessRefusal } from '@/lib/api/errors';
import { OpenIngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

const POLL_MS = 2000;

export type CurationJobOutcome = { job: IngestionJobDetail } | { error: unknown };

/** Polls the ingestion job a queued curation command named; `onSettled` fires once it ends. */
export function useCurationJob(
  jobId: string | null,
  onSettled: (outcome: CurationJobOutcome) => void
) {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: runKeys.curationJob(scopeKey, jobId),
    queryFn: jobId === null ? skipToken : ({ signal }) => ingestionsAPI.get(jobId, { signal }),
    ...boundedStatusRetry((error) => !isAccessRefusal(error)),
    refetchInterval: ({ state }) =>
      state.status === 'error' || (state.data && !OPEN_JOB_STATUSES.has(state.data.status))
        ? false
        : POLL_MS,
  });
  const job = query.data;
  const finished =
    job !== undefined && job.id === jobId && TERMINAL_JOB_STATUSES.has(job.status) ? job : null;
  const refusal = query.isError && isAccessRefusal(query.error) ? query.error : null;

  const settled = useRef(onSettled);
  const reported = useRef<string | null>(null);
  useEffect(() => {
    settled.current = onSettled;
  });
  useEffect(() => {
    if (jobId === null || reported.current === jobId) return;
    if (finished !== null) {
      reported.current = jobId;
      settled.current({ job: finished });
    } else if (refusal !== null) {
      reported.current = jobId;
      settled.current({ error: refusal });
    }
  }, [finished, jobId, refusal]);

  return {
    active:
      jobId !== null &&
      (job === undefined || OPEN_JOB_STATUSES.has(job.status)) &&
      refusal === null,
    unreadable: jobId !== null && query.isError && refusal === null,
    rechecking: query.isFetching,
    recheck: () => void query.refetch(),
  };
}

export function useReversalJob(runId: string, onSettled: (outcome: CurationJobOutcome) => void) {
  const { scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const [started, setStarted] = useState<string | null>(null);
  const openKey = runKeys.openReversal(scopeKey, runId);
  const open = useQuery({
    queryKey: openKey,
    queryFn: async ({ signal }) =>
      (
        await ingestionsAPI.listForRun(
          runId,
          { kind: 'reverse_remap', status: OpenIngestionJobStatusSchema.options },
          { signal }
        )
      ).jobs.find((job) => OPEN_JOB_STATUSES.has(job.status))?.id ?? null,
    // Read once per mount; a refetch that lands after the job ends would skip its settlement.
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const job = useCurationJob(started ?? open.data ?? null, (outcome) => {
    setStarted(null);
    queryClient.setQueryData(openKey, null);
    onSettled(outcome);
  });
  return { ...job, busy: job.active || open.isPending, track: setStarted };
}
