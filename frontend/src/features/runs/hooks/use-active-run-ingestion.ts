'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { boundedStatusRetry, TERMINAL_JOB_STATUSES } from '@/features/upload/ingestion-polling';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAccessRefusal } from '@/lib/api/errors';
import type { RunIngestionHistoryResponse } from '@/lib/validation/ingestion.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

const POLL_MS = 2000;

function activeJob(history: RunIngestionHistoryResponse | undefined) {
  return history?.jobs.find((job) => !TERMINAL_JOB_STATUSES.has(job.status)) ?? null;
}

/** The run's newest unfinished ingestion job; `onSettled` fires once it finishes. */
export function useActiveRunIngestion(runId: string, onSettled: () => void) {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: runKeys.ingestions(scopeKey, runId),
    queryFn: ({ signal }) => ingestionsAPI.listForRun(runId, {}, { signal }),
    ...boundedStatusRetry((error) => !isAccessRefusal(error)),
    refetchInterval: ({ state }) =>
      state.status === 'error' || activeJob(state.data) === null ? false : POLL_MS,
  });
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

  return {
    job: active,
    unreadable: active !== null && query.isError,
    rechecking: query.isFetching,
    recheck: () => void query.refetch(),
  };
}
