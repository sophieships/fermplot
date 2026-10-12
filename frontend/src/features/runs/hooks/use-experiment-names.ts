'use client';

import { useQueries } from '@tanstack/react-query';
import { useMemo } from 'react';
import { experimentKeys } from '@/features/experiments/lib/query-keys';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';
import { EXPERIMENT_PAGE_SIZE, useWorkspaceExperiments } from './use-workspace-experiments';

export function useExperimentNames(
  enabled: boolean,
  neededIds: readonly string[]
): ReadonlyMap<string, string> {
  const { scopeKey } = useCurrentUser();
  const { experiments, status } = useWorkspaceExperiments(enabled);

  const listed = useMemo(
    () => new Map(experiments.map((experiment) => [experiment.id, experiment.name])),
    [experiments]
  );

  // A page shorter than the limit holds every experiment in the workspace, so an id missing
  // from it would only read a 404.
  const pageIsFull = status === 'ready' && experiments.length >= EXPERIMENT_PAGE_SIZE;
  const missing = useMemo(
    () =>
      enabled && pageIsFull
        ? [...new Set(neededIds)].filter((id) => !listed.has(id)).sort()
        : [],
    [enabled, pageIsFull, neededIds, listed]
  );

  const fetched = useQueries({
    queries: missing.map((id) => ({
      queryKey: experimentKeys.detail(scopeKey, id),
      queryFn: ({ signal }: { signal: AbortSignal }) => experimentsAPI.get(id, { signal }),
      retry: retryUnlessRefused,
    })),
    combine: (results) =>
      results.flatMap((result) =>
        result.data ? [[result.data.id, result.data.name] as const] : []
      ),
  });

  return useMemo(
    () =>
      new Map(
        [...listed, ...fetched]
          // Blank names are filtered out: a stored empty string would win over every consumer's
          // `?? id-prefix` fallback.
          .filter(([, name]) => name.trim().length > 0)
      ),
    [listed, fetched]
  );
}
