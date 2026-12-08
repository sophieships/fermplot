'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { RATE_LIMIT_RETRY } from '@/lib/api/rate-limit-retry';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const POLL_MS = 2000;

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
        // Each file runs an upload command keyed by its batch position, so retrying
        // this keyless step cannot upload a file twice.
        const read = await sourceFilesAPI.ingestBatch(batchId, { retry: RATE_LIMIT_RETRY });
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
