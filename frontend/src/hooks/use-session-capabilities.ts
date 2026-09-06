'use client';

import { useRef } from 'react';
import { isAPIError } from '@/lib/api/errors';
import { useQuery } from '@tanstack/react-query';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import type { PlanningOperation } from '@/lib/validation/capabilities.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export function useSessionCapabilities() {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const workspaceId = principal?.active_workspace?.id ?? null;
  const enabled = workspaceId !== null && !isSwitching;
  const query = useQuery({
    queryKey: ['session-capabilities', scopeKey, workspaceId, principal?.active_workspace?.role],
    queryFn: ({ signal }) => capabilitiesAPI.get({ signal, workspaceId }),
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });
  const revokedThrough = useRef(0);
  if (isAPIError(query.error) && [401, 403, 404].includes(query.error.status)) {
    revokedThrough.current = Math.max(revokedThrough.current, query.dataUpdatedAt);
  }
  const retainedData =
    enabled &&
    query.dataUpdatedAt > revokedThrough.current &&
    query.data?.workspace_id === workspaceId &&
    !query.data.context_required
      ? query.data
      : undefined;
  const data = !query.error ? retainedData : undefined;
  function permits(source: typeof data, operation: PlanningOperation): boolean {
    const planning = source?.capabilities.planning;
    const read = operation === 'experiments.read' || operation === 'experiments.export';
    return Boolean(
      planning && (read || planning.enabled) && planning.operations.includes(operation)
    );
  }
  function can(operation: PlanningOperation): boolean {
    return permits(data, operation);
  }
  function retains(operation: PlanningOperation): boolean {
    return permits(retainedData, operation);
  }
  return {
    can,
    retains,
    data,
    isLoading: enabled && query.isPending,
    error: query.error,
    refresh: query.refetch,
    writeUnavailableReason: query.error
      ? 'Write availability could not be verified. Existing study records remain readable.'
      : enabled && query.isPending
        ? 'Checking write availability…'
        : 'Planning changes are unavailable in this workspace.',
  };
}
