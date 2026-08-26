'use client';

import { useEffect, useState } from 'react';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import type { Experiment } from '@/lib/validation/experiments.schema';

/**
 * The largest page `GET /api/experiments` serves — `limit` is capped at 200 in
 * `list_experiments` (`backend/app/api/endpoints/experiments.py`), so asking for more is a
 * 422 rather than a longer page. The page is ordered `created_at DESC`, so what a caller
 * gets is the 200 newest.
 */
export const EXPERIMENT_PAGE_SIZE = 200;

/**
 * Where the one request has got to.
 *
 * `idle` and `loading` are separate from a `ready` empty page because the two read
 * differently to a reader: a picker that says "no experiments" while the answer is still
 * in flight is stating a fact about the workspace that it does not have yet.
 */
export type ExperimentsStatus = 'idle' | 'loading' | 'ready' | 'failed';

const NO_EXPERIMENTS: readonly Experiment[] = [];

/**
 * The workspace's experiments, fetched once, only where something asks for them.
 *
 * One bounded list request rather than one read per experiment or a search round trip per
 * keystroke: 200 rows filter fine in the browser, which is what `PickerList` already does
 * for every other value list. In a workspace with more than that, an older experiment is
 * not here and its callers fall back to the id prefix they already displayed — as they do
 * when the request fails, which is why this reports a status rather than throwing.
 *
 * Plain state rather than react-query, matching the rest of this view: `FilterChipBar` is
 * rendered bare in `components/__tests__/runs-toolbar-wrap.test.tsx`, with neither a
 * QueryClientProvider nor an AuthProvider above it, so a `useQuery` keyed on the auth
 * scope would throw there. A workspace switch is still safe without a scope-keyed cache —
 * `WorkspaceAppShell` remounts the whole subtree on `key={scopeKey}`, which discards this
 * state.
 */
export function useWorkspaceExperiments(enabled: boolean): {
  experiments: readonly Experiment[];
  status: ExperimentsStatus;
} {
  const [experiments, setExperiments] = useState<readonly Experiment[]>(NO_EXPERIMENTS);
  const [status, setStatus] = useState<ExperimentsStatus>('idle');

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setStatus('loading');
    experimentsAPI
      .list({ limit: EXPERIMENT_PAGE_SIZE }, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        setExperiments(response.experiments);
        setStatus('ready');
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        logError(error, { context: 'useWorkspaceExperiments' });
        setStatus('failed');
      });
    return () => controller.abort();
  }, [enabled]);

  return { experiments, status };
}
