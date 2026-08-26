'use client';

import { useMemo } from 'react';
import { useWorkspaceExperiments } from './use-workspace-experiments';

/**
 * Experiment names by id, for the places the runs list would otherwise show a raw UUID.
 *
 * A derivation of the one bounded list read (`useWorkspaceExperiments`), not a second
 * request: grouping renders a header per experiment on the page, and a per-id read would
 * be a request per header. The filter chip's label reads the same map.
 *
 * A missing name degrades a label, it does not break the list — an experiment past the
 * fetched page, or a failed request, leaves callers with the id prefix they already
 * display. That is why there is no error state here.
 */
export function useExperimentNames(enabled: boolean): ReadonlyMap<string, string> {
  const { experiments } = useWorkspaceExperiments(enabled);

  return useMemo(
    () =>
      new Map(
        experiments
          // Blank names are filtered out rather than stored: the column is only NOT NULL,
          // and a stored empty string would win over every consumer's `?? id-prefix`
          // fallback and render a label with no text at all.
          .filter((experiment) => experiment.name.trim().length > 0)
          .map((experiment) => [experiment.id, experiment.name])
      ),
    [experiments]
  );
}
