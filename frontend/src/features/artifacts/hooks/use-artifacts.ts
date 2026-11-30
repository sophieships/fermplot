'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type {
  ArtifactPage,
  ArtifactRequestPage,
  ArtifactRequestRead,
  ArtifactState,
  DataState,
} from '@/lib/api/endpoints/artifacts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { isAccessRefusal } from '@/lib/api/errors';
import {
  type ArtifactKindName,
  type ArtifactRequestState,
  OpenArtifactRequestStateSchema,
} from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export function isOpenRequest(request: { state: ArtifactRequestState }): boolean {
  return OpenArtifactRequestStateSchema.safeParse(request.state).success;
}

/** The narrowing `GET /api/artifacts` applies itself; a cursor belongs to one selection. */
export type ArtifactNarrowing = {
  state?: ArtifactState;
  kind?: ArtifactKindName;
  freshness?: DataState;
};

/**
 * Server-paged artifacts. Narrowing by freshness scans a bounded window per request, so a
 * page can come back short of the limit and still carry a cursor to continue from.
 */
export function useArtifactPages(narrowing: ArtifactNarrowing) {
  const { scopeKey, isSwitching } = useCurrentUser();
  const { state, kind, freshness } = narrowing;
  return useInfiniteQuery<ArtifactPage>({
    queryKey: ['artifacts', scopeKey, state ?? 'all', kind ?? 'all', freshness ?? 'all'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      artifactsAPI.list(
        { state, kind, freshness, cursor: (pageParam as string | undefined) ?? undefined },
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
 * started answering 403. A failure that is not a refusal is asked again, so one lost status
 * check does not leave a preparation that never resolves.
 */
export function requestPollInterval(
  status: 'pending' | 'error' | 'success',
  items: readonly ArtifactRequestRead[] | undefined,
  error: unknown
): number | false {
  if (status === 'error') return isAccessRefusal(error) ? false : JOB_POLL_MS;
  if (status !== 'success') return false;
  return (items ?? []).some(isOpenRequest) ? JOB_POLL_MS : false;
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
    refetchInterval: (query) =>
      requestPollInterval(query.state.status, query.state.data?.items, query.state.error),
    staleTime: 0,
    gcTime: 0,
  });
}
