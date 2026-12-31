import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useRef } from 'react';
import { type RunDetail, runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  isNewerDataRevision,
  parseRunDataRevisionMessage,
  RUN_DATA_REVISION_CHANNEL,
} from '@/lib/run-data-revision-sync';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';

/** The cached run record with the ETag its next conditional read presents. */
interface RunDetailRecord {
  run: RunDetail;
  etag: string | null;
}

interface UseRunDetailResult {
  run: RunDetail | null;
  loading: boolean;
  notFound: boolean;
  error: string | null;
  reload: () => void;
  /** Install the exact mutation revision, or conditionally revalidate when absent. */
  refreshData: (dataRevision?: DataRevision, catalogFingerprint?: string) => void;
}

export function useRunDetail(runId: string): UseRunDetailResult {
  const { scopeKey } = useCurrentUser();
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => runKeys.detail(scopeKey, runId), [scopeKey, runId]);
  const channelRef = useRef<BroadcastChannel | null>(null);

  const query = useQuery({
    queryKey,
    queryFn: async ({ signal, client }) => {
      const cached = client.getQueryData<RunDetailRecord>(queryKey);
      let result = await runsAPI.getConditional(runId, cached?.etag ?? undefined, { signal });
      const latest = client.getQueryData<RunDetailRecord>(queryKey);
      if (result.notModified) {
        if (latest) return latest;
        result = await runsAPI.getConditional(runId, undefined, { signal });
        if (result.notModified) return cached as RunDetailRecord;
      }
      // A mutation receipt may have installed a newer revision while this read was in
      // flight; the older record must not replace it.
      if (latest && isNewerDataRevision(latest.run.data_revision, result.data.data_revision)) {
        return latest;
      }
      return { run: result.data, etag: result.etag };
    },
    refetchInterval: ({ state }) => (state.data?.run.replacing_file ? 3000 : false),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: false,
    meta: { handledErrorStatus: 404 },
  });

  const discardOlderRunData = useCallback(
    (dataRevision: DataRevision) => {
      const dataKey = runKeys.dataAll(scopeKey, runId);
      void queryClient.cancelQueries({ queryKey: dataKey }).then(() => {
        queryClient.removeQueries({
          queryKey: dataKey,
          predicate: (candidate) => candidate.queryKey[3] !== dataRevision,
        });
      });
    },
    [queryClient, runId, scopeKey]
  );

  const installDataRevision = useCallback(
    (dataRevision: DataRevision, broadcast: boolean) => {
      const current = queryClient.getQueryData<RunDetailRecord>(queryKey);
      if (!current || !isNewerDataRevision(dataRevision, current.run.data_revision)) return;
      queryClient.setQueryData<RunDetailRecord>(queryKey, {
        ...current,
        run: { ...current.run, data_revision: dataRevision },
      });
      discardOlderRunData(dataRevision);
      if (broadcast) channelRef.current?.postMessage({ scopeKey, runId, dataRevision });
    },
    [discardOlderRunData, queryClient, queryKey, runId, scopeKey]
  );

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

  const refreshData = useCallback(
    (dataRevision?: DataRevision, catalogFingerprint?: string) => {
      const current = queryClient.getQueryData<RunDetailRecord>(queryKey);
      if (catalogFingerprint && current && catalogFingerprint !== current.run.catalog_fingerprint) {
        void queryClient.cancelQueries({ queryKey });
        queryClient.setQueryData<RunDetailRecord>(queryKey, {
          ...current,
          run: { ...current.run, catalog_fingerprint: catalogFingerprint },
        });
      }
      if (dataRevision) installDataRevision(dataRevision, true);
      else void queryClient.invalidateQueries({ queryKey });
    },
    [installDataRevision, queryClient, queryKey]
  );

  const failure = query.data ? null : query.error;
  return {
    run: query.data?.run ?? null,
    loading: query.isPending,
    notFound: isAPIError(failure) && failure.status === 404,
    error:
      failure && !(isAPIError(failure) && failure.status === 404)
        ? getApiErrorMessage(failure)
        : null,
    reload: () => void query.refetch(),
    refreshData,
  };
}
