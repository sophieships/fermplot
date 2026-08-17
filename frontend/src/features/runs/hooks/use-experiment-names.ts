'use client';

import { useEffect, useState } from 'react';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';

/** The largest page `GET /api/experiments` serves (`limit` is capped at 200 server-side). */
const EXPERIMENT_NAME_PAGE_SIZE = 200;

const NO_NAMES: ReadonlyMap<string, string> = new Map();

/**
 * Experiment names by id, for the places the runs list would otherwise show a raw UUID.
 *
 * One bounded list request rather than one read per experiment: grouping renders a header
 * per experiment on the page, and a per-id read would be a request per header. Names beyond
 * that page — and a failed request — leave callers on the id they already displayed, which
 * is why this reports no error state: a missing name degrades the label, it does not break
 * the list.
 *
 * Plain state rather than react-query, matching the rest of this view: the runs list is not
 * mounted under a QueryClientProvider in every consumer.
 */
export function useExperimentNames(enabled: boolean): ReadonlyMap<string, string> {
  const [names, setNames] = useState<ReadonlyMap<string, string>>(NO_NAMES);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    experimentsAPI
      .list({ limit: EXPERIMENT_NAME_PAGE_SIZE }, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        // Blank names are filtered out rather than stored: the column is only NOT NULL, and
        // a stored empty string would win over every consumer's `?? id-prefix` fallback and
        // render a label with no text at all.
        setNames(
          new Map(
            response.experiments
              .filter((experiment) => experiment.name.trim().length > 0)
              .map((experiment) => [experiment.id, experiment.name])
          )
        );
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        logError(error, { context: 'useExperimentNames' });
      });
    return () => controller.abort();
  }, [enabled]);

  return names;
}
