'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import { EXPERIMENT_PAGE_SIZE, useWorkspaceExperiments } from './use-workspace-experiments';

const NO_NAMES: ReadonlyMap<string, string> = new Map();

export function useExperimentNames(
  enabled: boolean,
  neededIds: readonly string[]
): ReadonlyMap<string, string> {
  const { experiments, status } = useWorkspaceExperiments(enabled);
  const [fetched, setFetched] = useState<ReadonlyMap<string, string>>(NO_NAMES);
  const requested = useRef(new Set<string>());

  const listed = useMemo(
    () => new Map(experiments.map((experiment) => [experiment.id, experiment.name])),
    [experiments]
  );

  useEffect(() => {
    // A page shorter than the limit holds every experiment in the workspace, so an id missing
    // from it would only read a 404.
    if (!enabled || status !== 'ready' || experiments.length < EXPERIMENT_PAGE_SIZE) return;
    const missing = [...new Set(neededIds)].filter(
      (id) => !listed.has(id) && !requested.current.has(id)
    );
    for (const id of missing) {
      requested.current.add(id);
      experimentsAPI
        .get(id)
        .then((experiment) =>
          setFetched((current) => new Map(current).set(experiment.id, experiment.name))
        )
        .catch((error) => logError(error, { context: 'useExperimentNames', experimentId: id }));
    }
  }, [enabled, status, experiments.length, listed, neededIds]);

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
