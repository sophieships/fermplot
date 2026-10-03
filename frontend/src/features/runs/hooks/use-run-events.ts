'use client';

import { useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';

export function useRunEvents(
  runId: string,
  { enabled = true, dataRevision }: { enabled?: boolean; dataRevision?: string } = {}
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['run-events', scopeKey, runId, dataRevision],
    queryFn: async ({ signal }) => (await runsAPI.getEvents(runId, { signal })).events,
    enabled,
  });
}
