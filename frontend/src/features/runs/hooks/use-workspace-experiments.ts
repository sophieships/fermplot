'use client';

import { useCallback, useEffect, useState } from 'react';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { logError } from '@/lib/error-utils';

// Asking for more than 200 is a 422.
export const EXPERIMENT_PAGE_SIZE = 200;

export type ExperimentsStatus = 'idle' | 'loading' | 'ready' | 'failed';

const NO_EXPERIMENTS: readonly Experiment[] = [];

// Plain state, not react-query: `FilterChipBar` is rendered bare in
// `components/__tests__/runs-toolbar-wrap.test.tsx` with no QueryClientProvider above it.
// A workspace switch is still safe: `WorkspaceAppShell` remounts on `key={scopeKey}`.
export function useWorkspaceExperiments(enabled: boolean): {
  experiments: readonly Experiment[];
  status: ExperimentsStatus;
  error: unknown;
  retry: () => void;
} {
  const [experiments, setExperiments] = useState<readonly Experiment[]>(NO_EXPERIMENTS);
  const [status, setStatus] = useState<ExperimentsStatus>('idle');
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setStatus('loading');
    setError(null);
    experimentsAPI
      .list({ limit: EXPERIMENT_PAGE_SIZE }, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        setExperiments(response.experiments);
        setStatus('ready');
      })
      .catch((failure) => {
        if (controller.signal.aborted) return;
        logError(failure, { context: 'useWorkspaceExperiments' });
        setError(failure);
        setStatus('failed');
      });
    return () => controller.abort();
  }, [enabled, attempt]);

  return { experiments, status, error, retry };
}
