'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const POLL_MS = 2000;
// A step carries no Idempotency-Key, so the client would not resend it. Each file it runs is
// an upload command keyed by its batch position, so a resent step runs no file twice.
const STEP_RETRY = {
  times: 3,
  delay: 5000,
  shouldRetry: (error: unknown, attempt: number) =>
    attempt < 3 && isAPIError(error) && error.status === 429,
};

/** Runs a planned batch's ingest steps until no file is pending, then follows its jobs. */
export function useBatchIngest(batchId: string) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const generation = useRef(0);
  const [sending, setSending] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const outcome = useQuery({
    queryKey: ['source-file-batch', scopeKey, batchId],
    queryFn: ({ signal }) => sourceFilesAPI.readBatch(batchId, { signal }),
    enabled: !sending,
    staleTime: POLL_MS,
    retry: retryUnlessRefused,
    refetchInterval: ({ state }) => (state.data?.ingesting ? POLL_MS : false),
  });

  const ingest = useCallback(async () => {
    generation.current += 1;
    const mine = generation.current;
    setSending(true);
    setError(null);
    try {
      while (generation.current === mine) {
        const read = await sourceFilesAPI.ingestBatch(batchId, { retry: STEP_RETRY });
        if (generation.current !== mine) return;
        client.setQueryData(['source-file-batch', scopeKey, batchId], read);
        if (read.pending === 0) return;
      }
    } catch (failure) {
      logError(failure, { operation: 'ingestSourceFileBatch' });
      if (generation.current === mine) setError(getApiErrorMessage(failure));
    } finally {
      if (generation.current === mine) setSending(false);
    }
  }, [batchId, client, scopeKey]);

  useEffect(() => {
    void ingest();
    return () => {
      generation.current += 1;
    };
  }, [ingest]);

  return { outcome, sending, error, resume: ingest };
}
