import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { EXPERIMENT_PAGE_SIZE, useWorkspaceExperiments } from '@/hooks/use-workspace-experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { retryUnlessRefused } from '@/lib/query-client';
import type { RunView } from '@/lib/run-types';
import { useCurrentUser } from '@/providers/auth-provider';

export function useExperimentNames(runs: RunView[], filterId = '') {
  const { scopeKey } = useCurrentUser();
  const projected = useMemo(() => {
    const names = new Map<string, string>();
    for (const run of runs) {
      if (run.experimentId && run.experimentName?.trim()) {
        names.set(run.experimentId, run.experimentName);
      }
    }
    return names;
  }, [runs]);

  // A filter still needs its label when no row matches it.
  const missing = Boolean(filterId && !projected.has(filterId));
  const { experiments, status } = useWorkspaceExperiments(missing);
  const listed = experiments.find((experiment) => experiment.id === filterId);
  const detail = useQuery({
    queryKey: experimentKeys.detail(scopeKey, filterId),
    enabled: missing && !listed && status === 'ready' && experiments.length >= EXPERIMENT_PAGE_SIZE,
    queryFn: ({ signal }) => experimentsAPI.get(filterId, { signal }),
    retry: retryUnlessRefused,
  });
  const name = listed?.name ?? detail.data?.name;
  return useMemo(
    () => (missing && name?.trim() ? new Map(projected).set(filterId, name) : projected),
    [projected, missing, filterId, name]
  );
}
