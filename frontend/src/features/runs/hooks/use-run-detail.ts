'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';

export interface UseRunDetailResult {
  run: RunDetail | null;
  loading: boolean;
  /** The run id does not resolve — a stale link, or a run in another workspace. */
  notFound: boolean;
  /** Anything else that stopped the read, already turned into a sentence. */
  error: string | null;
  reload: () => void;
  /** Replaces the loaded record after a write — a rename, a restore. */
  setRun: (run: RunDetail) => void;
  /**
   * Bumped when something outside the Data tab changed what it would plot: a curation
   * action, an assay entry. The tab refetches on it rather than polling.
   */
  dataRefreshKey: number;
  refreshData: () => void;
}

/**
 * One run's record, kept for as long as the page is looking at that id.
 *
 * Split out of `page.tsx` so the page is a composition and this is the only place that
 * knows how a run is read. The failure states are scoped to the id that produced them:
 * navigating between two run pages re-runs the effect, and a 404 left over from the
 * previous id would otherwise render "Run not found" over the new one for a frame.
 */
export function useRunDetail(runId: string): UseRunDetailResult {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failureRunId, setFailureRunId] = useState<string | null>(null);
  const [dataRefreshKey, setDataRefreshKey] = useState(0);
  const requestControllerRef = useRef<AbortController | null>(null);

  const reload = useCallback(async () => {
    requestControllerRef.current?.abort();
    const controller = new AbortController();
    requestControllerRef.current = controller;
    try {
      setLoading(true);
      setError(null);
      setNotFound(false);
      setFailureRunId(null);
      const response = await runsAPI.get(runId, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setRun(response);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { runId, operation: 'fetchRun' });
      setFailureRunId(runId);
      if (isAPIError(err) && err.status === 404) {
        setNotFound(true);
      } else {
        setError(err instanceof Error ? err.message : 'Failed to load run');
      }
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void reload();
    return () => requestControllerRef.current?.abort();
  }, [reload]);

  const refreshData = useCallback(() => setDataRefreshKey((value) => value + 1), []);

  return {
    // `run` still holds the previous id's record for the first render after a navigation.
    run: run?.id === runId ? run : null,
    loading,
    notFound: notFound && failureRunId === runId,
    error: failureRunId === runId ? error : null,
    reload: () => void reload(),
    setRun,
    dataRefreshKey,
    refreshData,
  };
}
