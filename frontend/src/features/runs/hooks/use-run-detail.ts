'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';
import { runDataRunKey } from '@/features/runs/lib/run-data-query';
import {
  isNewerDataRevision,
  parseRunDataRevisionMessage,
  RUN_DATA_REVISION_CHANNEL,
} from '@/features/runs/lib/run-data-revision-sync';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export interface UseRunDetailResult {
  run: RunDetail | null;
  loading: boolean;
  notFound: boolean;
  error: string | null;
  reload: () => void;
  setRun: (run: RunDetail) => void;
  /** Install the exact mutation revision, or conditionally revalidate when absent. */
  refreshData: (dataRevision?: DataRevision) => void;
}

/** One conditionally revalidated run record and its cross-tab scientific revision. */
export function useRunDetail(runId: string): UseRunDetailResult {
  const { scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const [run, setRunState] = useState<RunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failureRunId, setFailureRunId] = useState<string | null>(null);
  const requestControllerRef = useRef<AbortController | null>(null);
  const runRef = useRef<RunDetail | null>(null);
  const etagRef = useRef<{ runId: string; value: string } | null>(null);
  const channelRef = useRef<BroadcastChannel | null>(null);

  const replaceRun = useCallback((nextRun: RunDetail) => {
    runRef.current = nextRun;
    setRunState(nextRun);
  }, []);

  const discardOlderRunData = useCallback(
    (dataRevision: DataRevision) => {
      const queryKey = runDataRunKey(scopeKey, runId);
      void queryClient.cancelQueries({ queryKey }).then(() => {
        queryClient.removeQueries({
          queryKey,
          predicate: (query) => query.queryKey[3] !== dataRevision,
        });
      });
    },
    [queryClient, runId, scopeKey]
  );

  const installDataRevision = useCallback(
    (dataRevision: DataRevision, broadcast = true) => {
      const current = runRef.current;
      if (!current || current.id !== runId) return;
      if (!isNewerDataRevision(dataRevision, current.data_revision)) return;
      replaceRun({ ...current, data_revision: dataRevision });
      discardOlderRunData(dataRevision);
      if (broadcast) {
        channelRef.current?.postMessage({ scopeKey, runId, dataRevision });
      }
    },
    [discardOlderRunData, replaceRun, runId, scopeKey]
  );

  const load = useCallback(
    async (background = false) => {
      requestControllerRef.current?.abort();
      const controller = new AbortController();
      requestControllerRef.current = controller;
      const hasCurrentRun = runRef.current?.id === runId;
      try {
        if (!background || !hasCurrentRun) setLoading(true);
        setError(null);
        setNotFound(false);
        setFailureRunId(null);
        const priorEtag = etagRef.current?.runId === runId ? etagRef.current.value : undefined;
        // A few embedded consumers still provide the pre-conditional `runsAPI` surface.
        // The shipped client always has `getConditional`; the fallback keeps those
        // consumers functional while still using cancellation and schema validation.
        const result =
          typeof runsAPI.getConditional === 'function'
            ? await runsAPI.getConditional(runId, priorEtag, { signal: controller.signal })
            : {
                notModified: false as const,
                data: await runsAPI.get(runId, { signal: controller.signal }),
                etag: undefined,
              };
        if (controller.signal.aborted || result.notModified) return;
        if (result.etag) etagRef.current = { runId, value: result.etag };
        const previous = runRef.current;
        if (
          previous?.id === runId &&
          isNewerDataRevision(result.data.data_revision, previous.data_revision)
        ) {
          discardOlderRunData(result.data.data_revision);
        }
        replaceRun(result.data);
      } catch (caught) {
        if (controller.signal.aborted) return;
        logError(caught, { runId, operation: background ? 'revalidateRun' : 'fetchRun' });
        if (!background || !hasCurrentRun) {
          setFailureRunId(runId);
          if (isAPIError(caught) && caught.status === 404) setNotFound(true);
          else setError(caught instanceof Error ? caught.message : 'Failed to load run');
        }
      } finally {
        if (!controller.signal.aborted && (!background || !hasCurrentRun)) setLoading(false);
      }
    },
    [discardOlderRunData, replaceRun, runId]
  );

  useEffect(() => {
    void load();
    return () => requestControllerRef.current?.abort();
  }, [load]);

  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    const channel = new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
    channelRef.current = channel;
    channel.onmessage = (event) => {
      const message = parseRunDataRevisionMessage(event.data);
      if (!message || message.scopeKey !== scopeKey || message.runId !== runId) return;
      installDataRevision(message.dataRevision, false);
    };
    return () => {
      channel.close();
      if (channelRef.current === channel) channelRef.current = null;
    };
  }, [installDataRevision, runId, scopeKey]);

  useEffect(() => {
    const revalidate = () => void load(true);
    window.addEventListener('focus', revalidate);
    window.addEventListener('online', revalidate);
    return () => {
      window.removeEventListener('focus', revalidate);
      window.removeEventListener('online', revalidate);
    };
  }, [load]);

  const refreshData = useCallback(
    (dataRevision?: DataRevision) => {
      if (dataRevision) installDataRevision(dataRevision);
      else void load(true);
    },
    [installDataRevision, load]
  );

  return {
    run: run?.id === runId ? run : null,
    loading,
    notFound: notFound && failureRunId === runId,
    error: failureRunId === runId ? error : null,
    reload: () => void load(),
    setRun: replaceRun,
    refreshData,
  };
}
