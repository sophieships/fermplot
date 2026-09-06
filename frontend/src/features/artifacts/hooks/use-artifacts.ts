'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import type {
  ArtifactPage,
  ArtifactRequestPage,
  ArtifactState,
} from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export const ARTIFACTS_PAGE_SIZE = 25;

export function useArtifactPages(state: ArtifactState | undefined) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery<ArtifactPage>({
    queryKey: ['artifacts', scopeKey, state ?? 'all'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      artifactsAPI.list(
        { limit: ARTIFACTS_PAGE_SIZE, ...(state ? { state } : {}), ...(pageParam ? { cursor: pageParam as string } : {}) },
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

const OPEN_STATES = new Set(['queued', 'running']);
const JOB_POLL_MS = 4000;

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
      query.state.data?.items.some((item) => OPEN_STATES.has(item.state)) ? JOB_POLL_MS : false,
    staleTime: 0,
    gcTime: 0,
  });
}
