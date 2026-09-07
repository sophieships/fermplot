'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef } from 'react';
import { screeningImportsAPI } from '@/lib/api/endpoints/screening-imports';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { runDataRunKey } from '@/features/runs/lib/run-data-query';
import { isTerminal } from '../lib/screening-import';

export const FAST_POLL_MS = 2_000;
export const SLOW_POLL_MS = 10_000;
export const SLOW_POLL_AFTER_MS = 30_000;

const retry = (attempt: number, error: unknown) =>
  !(isAPIError(error) && [401, 403, 404].includes(error.status)) && attempt < 1;

function usePublicationPollInterval() {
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

/**
 * Durable state for one batch id. The id survives a reload in the URL, so a reader who closed
 * the tab mid-publication comes back to the same batch rather than to a lost job.
 */
export function useScreeningBatch(batchId: string | null) {
  const { scopeKey } = useCurrentUser();
  const interval = usePublicationPollInterval();
  return useQuery({
    queryKey: ['screening-import', scopeKey, batchId],
    queryFn: ({ signal }) => screeningImportsAPI.batch(batchId as string, { signal }),
    enabled: batchId !== null,
    retry,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) => interval(Boolean(query.state.data && !isTerminal(query.state.data))),
  });
}

/** The immutable manifest, read once a batch reports itself published. */
export function useScreeningResult(batchId: string | null, published: boolean) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ['screening-import-result', scopeKey, batchId],
    queryFn: ({ signal }) => screeningImportsAPI.result(batchId as string, { signal }),
    enabled: published && batchId !== null,
    retry,
    staleTime: 0,
    gcTime: 0,
  });
  useEffect(() => {
    if (!query.data) return;
    const { experiment_id, run_revisions } = query.data.manifest;
    const keys = [
      experimentKeys.detail(scopeKey, experiment_id),
      experimentKeys.list(scopeKey, {}).slice(0, 2),
      ['binding-runs', scopeKey],
      ['study-run-choices', scopeKey],
      ['dashboard', scopeKey, 'runs'],
      ['analytics', scopeKey, 'runs'],
      ...run_revisions.flatMap(({ run_id }) => [
        runDataRunKey(scopeKey, run_id),
        ['analysis', scopeKey, run_id],
        ['run-assay-count', scopeKey, run_id],
        ['run-mapping-count', scopeKey, run_id],
        ['run-phases', scopeKey, run_id],
      ]),
    ];
    for (const queryKey of keys) void client.invalidateQueries({ queryKey });
  }, [client, query.data, scopeKey]);
  return query;
}
