'use client';

import { useEffect, useState } from 'react';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';

/**
 * The largest page `GET /api/experiments` serves — `limit` is capped at 200 in
 * `list_experiments` (`backend/app/api/endpoints/experiments.py`), so asking for more is a
 * 422 rather than a longer page.
 */
const EXPERIMENT_NAME_PAGE_SIZE = 200;

const NO_NAMES: ReadonlyMap<string, string> = new Map();

/**
 * Experiment names by id, for the places the runs list would otherwise show a raw UUID.
 *
 * One bounded list request rather than one read per experiment: grouping renders a header
 * per experiment on the page, and a per-id read would be a request per header. The filter
 * chip accepts the same read rather than adding a second code path for one name.
 *
 * The page is the 200 newest experiments, so in a workspace with more than that, an older
 * experiment has no name here and its callers keep the id prefix they already displayed —
 * as they do when the request fails. That is why this reports no error state: a missing
 * name degrades a label, it does not break the list.
 *
 * Plain state rather than react-query, matching the rest of this view: the runs feature's
 * test harness (`features/runs/__tests__/test-utils.tsx`) renders this view without a
 * QueryClientProvider, so a `useQuery` here would throw there. A workspace switch is still
 * safe without a scope-keyed cache — `WorkspaceAppShell` remounts the whole subtree on
 * `key={scopeKey}`, which discards this state.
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
