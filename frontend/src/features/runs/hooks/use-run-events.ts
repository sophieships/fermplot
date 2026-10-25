'use client';

import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

export function useRunEvents(
  runId: string,
  { enabled = true, dataRevision }: { enabled?: boolean; dataRevision?: string } = {}
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: runKeys.events(scopeKey, runId, dataRevision),
    queryFn: async ({ signal }) => (await runsAPI.getEvents(runId, { signal })).events,
    enabled,
  });
}
