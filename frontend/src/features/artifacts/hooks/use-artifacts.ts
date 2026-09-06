'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import type {
  ArtifactPage,
  ArtifactRequestPage,
  ArtifactRequestRead,
  ArtifactRequestState,
  ArtifactState,
} from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';

/** The request states a durable materialization request can still leave. */
export const OPEN_REQUEST_STATES: readonly ArtifactRequestState[] = ['queued', 'running'];

export function useArtifactPages(state: ArtifactState | undefined) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery<ArtifactPage>({
    queryKey: ['artifacts', scopeKey, state ?? 'all'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      artifactsAPI.list(
        { ...(state ? { state } : {}), ...(pageParam ? { cursor: pageParam as string } : {}) },
        { signal }
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useArtifact(artifactId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['artifact', scopeKey, artifactId, 'detail'],
    enabled: !isSwitching,
    queryFn: ({ signal }) => artifactsAPI.get(artifactId, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
}

export function useArtifactVersions(artifactId: string, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['artifact', scopeKey, artifactId, 'versions'],
    enabled,
    queryFn: ({ signal }) => artifactsAPI.versions(artifactId, {}, { signal }),
    staleTime: 0,
    gcTime: 0,
  });
}

export function useArtifactKinds() {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['artifact-kinds', scopeKey],
    queryFn: ({ signal }) => artifactsAPI.kinds({ signal }),
    staleTime: 5 * 60 * 1000,
  });
}

const JOB_POLL_MS = 4000;

/**
 * How long until the next poll, or `false` to stop. It reads the query's own status rather
 * than its last successful page: polling driven by stale data keeps asking a route that has
 * started answering 403.
 */
export function requestPollInterval(
  status: 'pending' | 'error' | 'success',
  items: readonly ArtifactRequestRead[] | undefined
): number | false {
  if (status !== 'success') return false;
  return (items ?? []).some((item) => OPEN_REQUEST_STATES.includes(item.state))
    ? JOB_POLL_MS
    : false;
}

/**
 * Durable materialization requests for one artifact. An open request is rediscovered on
 * every mount, so a reload during preparation finds the job rather than losing it.
 */
export function useArtifactRequests(artifactId: string, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery<ArtifactRequestPage>({
    queryKey: ['artifact', scopeKey, artifactId, 'requests'],
    enabled,
    queryFn: ({ signal }) => artifactsAPI.requests({ artifact_id: artifactId }, { signal }),
    refetchInterval: (query) => requestPollInterval(query.state.status, query.state.data?.items),
    staleTime: 0,
    gcTime: 0,
  });
}
