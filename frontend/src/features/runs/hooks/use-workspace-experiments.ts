'use client';

import { useEffect, useState } from 'react';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';
import type { Experiment } from '@/lib/validation/experiments.schema';

// `limit` is capped at 200 in `list_experiments` (`backend/app/api/endpoints/experiments.py`);
// asking for more is a 422.
export const EXPERIMENT_PAGE_SIZE = 200;

export type ExperimentsStatus = 'idle' | 'loading' | 'ready' | 'failed';

const NO_EXPERIMENTS: readonly Experiment[] = [];

// Plain state, not react-query: `FilterChipBar` is rendered bare in
// `components/__tests__/runs-toolbar-wrap.test.tsx` with no QueryClientProvider above it.
// A workspace switch is still safe: `WorkspaceAppShell` remounts on `key={scopeKey}`.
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
