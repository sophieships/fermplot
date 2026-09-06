'use client';

import { useRef } from 'react';
import { isAPIError } from '@/lib/api/errors';
import { useQuery } from '@tanstack/react-query';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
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
  // Planning reads stay available with planning disabled; every response operation,
  // reads included, exists only while the responses capability is enabled.
  function permits(source: typeof data, operation: SessionOperation): boolean {
    const family = operation.startsWith('experiments.') ? 'planning' : 'responses';
    const state = source?.capabilities[family];
    const read =
      family === 'planning' &&
      (operation === 'experiments.read' || operation === 'experiments.export');
    return Boolean(state && (read || state.enabled) && state.operations.includes(operation));
  }
  function can(operation: SessionOperation): boolean {
    return permits(data, operation);
  }
  function retains(operation: SessionOperation): boolean {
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
