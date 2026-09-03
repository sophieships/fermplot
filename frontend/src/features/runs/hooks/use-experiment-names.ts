'use client';

import { useMemo } from 'react';
import { useWorkspaceExperiments } from './use-workspace-experiments';

export function useExperimentNames(enabled: boolean): ReadonlyMap<string, string> {
  const { experiments } = useWorkspaceExperiments(enabled);

  return useMemo(
    () =>
      new Map(
        experiments
          // Blank names are filtered out: a stored empty string would win over every consumer's
          // `?? id-prefix` fallback.
          .filter((experiment) => experiment.name.trim().length > 0)
          .map((experiment) => [experiment.id, experiment.name])
      ),
    [experiments]
  );
}
