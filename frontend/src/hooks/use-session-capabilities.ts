'use client';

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
  const data = enabled && !query.error && query.data?.workspace_id === workspaceId && !query.data.context_required
    ? query.data : undefined;
  function can(operation: PlanningOperation): boolean {
    const planning = data?.capabilities.planning;
    const read = operation === 'experiments.read' || operation === 'experiments.export';
    return Boolean(planning && (read || planning.enabled) && planning.operations.includes(operation));
  }
  return {
    can,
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
